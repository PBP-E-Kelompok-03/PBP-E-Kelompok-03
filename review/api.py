
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Avg
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from django.core.cache import cache

from order.models import Order

from .models import Review
from .serializers import (
    ReviewCreateSerializer,
    ReviewEditSerializer,
    ReviewReplySerializer,
    ReviewSerializer,
)


# Mengambil relasi sekaligus agar query lebih efisien.
_RELATED = ("order__pembeli", "order__surprise_box__restaurant")


# Format respons error untuk Flutter.
def _fail(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({"error": message}, status=code)

# Menghapus cache setelah perubahan review tersimpan.
def _invalidate_review_cache():
    transaction.on_commit(cache.clear)


# ViewSet untuk seluruh endpoint Review & Rating.
class ReviewViewSet(viewsets.GenericViewSet):
    serializer_class = ReviewSerializer

    # Mengambil review aktif berdasarkan filter dan role pengguna.
    def get_queryset(self):
        reviews = Review.objects.filter(
            active=True
        ).select_related(*_RELATED)

        params = self.request.query_params
        user = self.request.user

        # Mitra hanya dapat melihat ulasan restoran miliknya.
        if user.is_partner:
            reviews = reviews.filter(
                order__surprise_box__restaurant__owner_id=user.pk
            )

        # Filter berdasarkan ID restoran.
        restaurant = params.get("restaurant")
        if restaurant and restaurant.isdigit():
            reviews = reviews.filter(
                order__surprise_box__restaurant_id=int(restaurant)
            )

        # Filter ulasan milik pengguna yang sedang login.
        if params.get("mine") == "1":
            reviews = reviews.filter(order__pembeli=user)

        return reviews.order_by("-created_at")

    # Mengubah objek Review menjadi JSON.
    def _serialize(self, review, request):
        return ReviewSerializer(
            review,
            context={"request": request}
        ).data

    # GET /api/review/reviews/
    # Menampilkan rata-rata rating, jumlah, dan daftar ulasan.
    def list(self, request):
        reviews = self.get_queryset()

        average = reviews.aggregate(avg=Avg("rating"))["avg"]

        data = ReviewSerializer(
            reviews[:50],
            many=True,
            context={"request": request}
        ).data

        return Response({
            "rating_avg": round(average, 1) if average is not None else 0,
            "review_count": reviews.count(),
            "reviews": data,
        })

    # GET /api/review/reviews/reviewable/
    # Mengambil pesanan selesai yang belum pernah diulas.
    @action(detail=False, methods=["get"])
    def reviewable(self, request):
        if not request.user.is_buyer:
            return _fail(
                "Hanya pembeli yang punya pesanan untuk direview.",
                status.HTTP_403_FORBIDDEN
            )

        orders = (
            Order.objects.filter(
                pembeli=request.user,
                status=Order.Status.COMPLETED,
                review__isnull=True,
            )
            .select_related("surprise_box__restaurant")
            .order_by("-dibuat_pada")
        )

        data = []

        for order in orders:
            restaurant = (
                order.surprise_box.restaurant
                if order.surprise_box else None
            )

            data.append({
                "order_id": order.id,
                "kode_pickup": order.kode_pickup,
                "restaurant_id": restaurant.id if restaurant else None,
                "restaurant_name": restaurant.nama if restaurant else "",
            })

        return Response({"orders": data})

    # POST /api/review/reviews/
    # Membuat ulasan baru berdasarkan pesanan pembeli.
    def create(self, request):
        if not request.user.is_buyer:
            return _fail(
                "Hanya pembeli yang boleh membuat review.",
                status.HTTP_403_FORBIDDEN
            )

        serializer = ReviewCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data

        try:
            # Transaksi untuk mencegah pembuatan review ganda.
            with transaction.atomic():
                order = (
                    Order.objects.select_for_update()
                    .filter(pk=data["order_id"])
                    .first()
                )

                # Validasi keberadaan dan kepemilikan pesanan.
                if order is None:
                    return _fail(
                        "Pesanan tidak ditemukan.",
                        status.HTTP_404_NOT_FOUND
                    )

                if order.pembeli_id != request.user.id:
                    return _fail(
                        "Kamu tidak boleh mereview pesanan orang lain.",
                        status.HTTP_403_FORBIDDEN
                    )

                # Review hanya boleh diberikan setelah pesanan selesai.
                if order.status != Order.Status.COMPLETED:
                    return _fail(
                        "Review hanya dapat diberikan setelah pesanan selesai.",
                        status.HTTP_403_FORBIDDEN
                    )

                # Satu pesanan hanya dapat memiliki satu review.
                if Review.objects.filter(order=order).exists():
                    return _fail(
                        "Pesanan ini sudah memiliki review.",
                        status.HTTP_409_CONFLICT
                    )

                # Menyimpan rating, komentar, dan tag ulasan.
                review = Review.objects.create(
                    order=order,
                    rating=data["rating"],
                    comment=data["comment"],
                    tags=data.get("tags", []),
                )

        except (IntegrityError, DjangoValidationError):
            if Review.objects.filter(
                order_id=data["order_id"]
            ).exists():
                return _fail(
                    "Pesanan ini sudah memiliki review.",
                    status.HTTP_409_CONFLICT
                )

            return _fail("Data review tidak valid.")
        
        _invalidate_review_cache()

        review = Review.objects.select_related(
            *_RELATED
        ).get(pk=review.pk)

        return Response(
            self._serialize(review, request),
            status=status.HTTP_201_CREATED
        )

    # POST /api/review/reviews/<id>/edit/
    # Mengedit ulasan selama belum dibalas oleh mitra.
    @action(detail=True, methods=["post"])
    def edit(self, request, pk=None):
        review = self.get_object()

        # Hanya pembeli pemilik ulasan yang boleh mengedit.
        if (
            not request.user.is_buyer
            or review.order.pembeli_id != request.user.id
        ):
            raise PermissionDenied(
                "Kamu tidak boleh mengedit review ini."
            )

        if review.owner_reply.strip():
            return _fail(
                "Review tidak dapat diedit karena restoran sudah membalas.",
                status.HTTP_403_FORBIDDEN
            )

        serializer = ReviewEditSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data

        # Data yang akan diperbarui.
        update_data = {
            "rating": data["rating"],
            "comment": data["comment"],
        }

        # Tag lama dipertahankan jika tag tidak dikirim.
        if "tags" in data:
            update_data["tags"] = data["tags"]

        # Mencegah perubahan jika ulasan sudah dibalas atau dihapus.
        updated = Review.objects.filter(
            pk=review.pk,
            active=True,
            owner_reply=""
        ).update(**update_data)

        if not updated:
            return _fail(
                "Review sudah dibalas atau tidak lagi aktif. Silakan muat ulang.",
                status.HTTP_403_FORBIDDEN
            )

        _invalidate_review_cache()
    
        review.refresh_from_db()

        return Response(self._serialize(review, request))

    # POST /api/review/reviews/<id>/delete/
    # Menghapus ulasan menggunakan soft delete.
    @action(detail=True, methods=["post"], url_path="delete")
    def remove(self, request, pk=None):
        review = self.get_object()

        # Hanya pembeli pemilik ulasan yang boleh menghapus.
        if (
            not request.user.is_buyer
            or review.order.pembeli_id != request.user.id
        ):
            raise PermissionDenied(
                "Kamu tidak boleh menghapus review ini."
            )

        if review.owner_reply.strip():
            return _fail(
                "Review tidak dapat dihapus karena restoran sudah membalas.",
                status.HTTP_403_FORBIDDEN
            )

        # Menonaktifkan review tanpa menghapusnya dari database.
        updated = Review.objects.filter(
            pk=review.pk,
            active=True,
            owner_reply=""
        ).update(active=False)

        if not updated:
            return _fail(
                "Review sudah dibalas atau tidak lagi aktif. Silakan muat ulang.",
                status.HTTP_403_FORBIDDEN
            )

        _invalidate_review_cache()
        return Response({
            "message": "Review berhasil dihapus."
        })

    # POST /api/review/reviews/<id>/reply/
    # Mitra memberikan balasan terhadap ulasan pelanggan.
    @action(detail=True, methods=["post"])
    def reply(self, request, pk=None):
        review = self.get_object()

        # Memastikan pengguna merupakan mitra restoran.
        if not request.user.is_partner:
            raise PermissionDenied(
                "Hanya mitra restoran yang boleh membalas review."
            )

        # Memastikan mitra adalah pemilik restoran tersebut.
        box = review.order.surprise_box

        if box is None or box.restaurant.owner_id != request.user.id:
            raise PermissionDenied(
                "Kamu bukan pemilik restoran ini."
            )

        # Review yang sudah dibalas tidak dapat dibalas kembali.
        if review.owner_reply.strip():
            return _fail(
                "Review ini sudah memiliki balasan.",
                status.HTTP_403_FORBIDDEN
            )

        serializer = ReviewReplySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Menyimpan balasan mitra.
        updated = Review.objects.filter(
            pk=review.pk,
            active=True,
            owner_reply=""
        ).update(
            owner_reply=serializer.validated_data["owner_reply"]
        )

        if not updated:
            return _fail(
                "Review sudah dibalas atau tidak lagi aktif.",
                status.HTTP_403_FORBIDDEN
            )

        _invalidate_review_cache()      
        review.refresh_from_db()

        return Response(self._serialize(review, request))
