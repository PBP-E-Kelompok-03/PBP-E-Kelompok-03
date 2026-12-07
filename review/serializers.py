
from rest_framework import serializers

from .models import Review


# Daftar tag yang diperbolehkan.
REVIEW_TAGS = [
    "Roti segar",
    "Porsi banyak",
    "Staf ramah",
    "Tepat waktu",
    "Worth it",
]


# SERIALIZER UNTUK MENAMPILKAN REVIEW (Django -> JSON)
class ReviewSerializer(serializers.ModelSerializer):

    # Informasi pesanan dan pembeli.
    order_id = serializers.IntegerField(read_only=True)
    reviewer = serializers.CharField(
        source="order.pembeli.username",
        read_only=True
    )

    # Informasi restoran.
    restaurant_id = serializers.SerializerMethodField()
    restaurant_name = serializers.SerializerMethodField()

    # Hak akses pengguna terhadap review.
    can_manage = serializers.SerializerMethodField()
    can_reply = serializers.SerializerMethodField()

    class Meta:
        model = Review
        fields = [
            "id",
            "order_id",
            "reviewer",
            "rating",
            "comment",
            "tags",
            "owner_reply",
            "created_at",
            "restaurant_id",
            "restaurant_name",
            "can_manage",
            "can_reply",
        ]

        # Seluruh field hanya digunakan untuk membaca data.
        read_only_fields = fields

    # Mengambil restoran melalui relasi pesanan.
    @staticmethod
    def _restaurant(review):
        box = review.order.surprise_box
        return box.restaurant if box else None

    # Mengambil pengguna yang sedang login.
    def _user(self):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        return user if user is not None and user.is_authenticated else None

    # Mengambil ID restoran.
    def get_restaurant_id(self, review):
        restaurant = self._restaurant(review)
        return restaurant.id if restaurant else None

    # Mengambil nama restoran.
    def get_restaurant_name(self, review):
        restaurant = self._restaurant(review)
        return restaurant.nama if restaurant else ""

    # Pembeli boleh edit dan hapus ulasan miliknya
    # selama belum dibalas oleh mitra.
    def get_can_manage(self, review):
        user = self._user()
        return bool(
            user
            and user.is_buyer
            and review.order.pembeli_id == user.pk
            and not review.owner_reply.strip()
        )

    # Mitra hanya boleh membalas ulasan restoran miliknya
    # yang belum memiliki balasan.
    def get_can_reply(self, review):
        user = self._user()
        restaurant = self._restaurant(review)
        return bool(
            user
            and user.is_partner
            and restaurant
            and restaurant.owner_id == user.pk
            and not review.owner_reply.strip()
        )


# SERIALIZER UNTUK DATA MASUK (Flutter -> Django)

# Digunakan ketika pembeli mengedit ulasan.
class ReviewEditSerializer(serializers.Serializer):

    # Validasi rating antara 1 sampai 5.
    rating = serializers.IntegerField(
        min_value=1,
        max_value=5,
        error_messages={
            "required": "Rating wajib diisi.",
            "invalid": "Rating harus berupa angka.",
            "min_value": "Rating minimal 1.",
            "max_value": "Rating maksimal 5.",
        },
    )

    # Komentar tidak boleh kosong.
    comment = serializers.CharField(
        error_messages={
            "required": "Komentar wajib diisi.",
            "blank": "Komentar tidak boleh kosong.",
        },
    )

    # Tag bersifat opsional dan harus sesuai pilihan.
    tags = serializers.ListField(
        child=serializers.ChoiceField(
            choices=REVIEW_TAGS
        ),
        required=False,
        allow_empty=True,
        max_length=len(REVIEW_TAGS),
    )

    # Mencegah tag yang sama dikirim lebih dari sekali.
    def validate_tags(self, value):
        if len(value) != len(set(value)):
            raise serializers.ValidationError(
                "Tag tidak boleh duplikat."
            )

        return value


# Digunakan ketika pembeli membuat ulasan baru.
# Mewarisi rating, komentar, dan tag dari ReviewEditSerializer.
class ReviewCreateSerializer(ReviewEditSerializer):

    order_id = serializers.IntegerField(
        error_messages={
            "required": "order_id wajib diisi.",
            "invalid": "order_id harus berupa angka.",
        },
    )


# Digunakan ketika mitra membalas ulasan.
class ReviewReplySerializer(serializers.Serializer):

    # Balasan bersifat opsional, tetapi jika dikirim
    # tidak boleh kosong dan maksimal 1000 karakter.
    owner_reply = serializers.CharField(
        max_length=1000,
        error_messages={
            "required": "Balasan wajib diisi.",
            "blank": "Balasan restoran tidak boleh kosong.",
            "max_length": "Balasan maksimal 1000 karakter.",
        },
    )
