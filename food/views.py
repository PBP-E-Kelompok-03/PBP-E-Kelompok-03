import ipaddress
import json
import socket
from urllib.parse import urljoin, urlparse

import requests
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from order.forms import MAX_PER_ORDER

from .api_client import FoodApiClient
from .forms import RestaurantForm, SurpriseBoxForm
from .models import Restaurant, SurpriseBox


def food_list(request):
    """
    Katalog Surprise Box murni dari model database ORM (SurpriseBox dan Restaurant).
    Mendukung pencarian nama paket atau nama restoran.
    """
    query = request.GET.get("q", "").strip()

    boxes_qs = SurpriseBox.objects.filter(
        is_active=True,
        restaurant__is_active=True,
    ).select_related("restaurant")

    if query:
        boxes_qs = boxes_qs.filter(
            Q(nama_paket__icontains=query) | Q(restaurant__nama__icontains=query)
        )

    surprise_boxes = list(boxes_qs)
    total_restaurants = len({b.restaurant_id for b in surprise_boxes})
    total_stock = sum(b.stok for b in surprise_boxes)

    context = {
        "surprise_boxes": surprise_boxes,
        "total_restaurants": total_restaurants,
        "total_stock": total_stock,
        "query": query,
        "is_from_db": True,
    }
    return render(request, "food/food_list.html", context)


def restaurant_detail(request, restaurant_id):
    """
    Detail restoran dan varian Surprise Box aktif murni dari model database ORM.
    """
    restaurant = get_object_or_404(Restaurant, id=restaurant_id, is_active=True)
    boxes = restaurant.surprise_boxes.filter(is_active=True)
    first_box = boxes.first()
    total_stock = sum(b.stok for b in boxes)

    return render(
        request,
        "food/restaurant_detail.html",
        {
            "restaurant": restaurant,
            "boxes": boxes,
            "first_box": first_box,
            "total_stock": total_stock,
            "max_per_order": MAX_PER_ORDER,
        },
    )


@login_required
def my_restaurants(request):
    restaurants = Restaurant.objects.filter(owner=request.user, is_active=True).prefetch_related("surprise_boxes")
    return render(request, "food/my_restaurants.html", {"restaurants": restaurants})


@login_required
def create_restaurant(request):
    if not (request.user.is_partner or request.user.is_staff):
        raise PermissionDenied("Hanya mitra restoran yang boleh menambah restoran.")
    form = RestaurantForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        restaurant = form.save(commit=False)
        restaurant.owner = request.user
        restaurant.save()
        messages.success(request, f"Restoran '{restaurant.nama}' berhasil ditambahkan.")
        return redirect("food:restaurant_detail", restaurant_id=restaurant.id)

    return render(request, "food/restaurant_form.html", {"form": form, "title": "Tambah Restoran Baru"})


@login_required
def edit_restaurant(request, restaurant_id):
    restaurant = get_object_or_404(Restaurant, id=restaurant_id, is_active=True)
    if restaurant.owner != request.user and not request.user.is_staff:
        raise PermissionDenied("Kamu tidak memiliki izin mengedit restoran ini.")

    form = RestaurantForm(request.POST or None, instance=restaurant)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Informasi restoran '{restaurant.nama}' berhasil diperbarui.")
        return redirect("food:restaurant_detail", restaurant_id=restaurant.id)

    return render(request, "food/restaurant_form.html", {"form": form, "title": f"Edit {restaurant.nama}", "restaurant": restaurant})


@login_required
def create_surprise_box(request, restaurant_id):
    restaurant = get_object_or_404(Restaurant, id=restaurant_id, is_active=True)
    if restaurant.owner != request.user and not request.user.is_staff:
        raise PermissionDenied("Kamu tidak memiliki izin mengelola paket restoran ini.")

    form = SurpriseBoxForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        box = form.save(commit=False)
        box.restaurant = restaurant
        box.save()
        messages.success(request, f"Surprise Box '{box.nama_paket}' berhasil ditambahkan.")
        return redirect("food:restaurant_detail", restaurant_id=restaurant.id)

    return render(
        request,
        "food/surprise_box_form.html",
        {"form": form, "restaurant": restaurant, "title": f"Tambah Paket di {restaurant.nama}"},
    )


@login_required
def edit_surprise_box(request, box_id):
    box = get_object_or_404(SurpriseBox, id=box_id, is_active=True)
    if box.restaurant.owner != request.user and not request.user.is_staff:
        raise PermissionDenied("Kamu tidak memiliki izin mengedit paket ini.")

    form = SurpriseBoxForm(request.POST or None, instance=box)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Paket '{box.nama_paket}' berhasil diperbarui.")
        return redirect("food:restaurant_detail", restaurant_id=box.restaurant.id)

    return render(
        request,
        "food/surprise_box_form.html",
        {"form": form, "restaurant": box.restaurant, "box": box, "title": f"Edit Paket: {box.nama_paket}"},
    )


@login_required
@require_POST
def delete_surprise_box(request, box_id):
    box = get_object_or_404(SurpriseBox, id=box_id)
    if box.restaurant.owner != request.user and not request.user.is_staff:
        raise PermissionDenied("Kamu tidak memiliki izin menghapus paket ini.")

    restaurant_id = box.restaurant.id
    box.is_active = False
    box.save()
    messages.success(request, f"Paket '{box.nama_paket}' telah dihapus.")
    return redirect("food:restaurant_detail", restaurant_id=restaurant_id)


def api_restaurants(request):
    """
    API JSON sebaran restoran untuk modul peta / partner menggunakan FoodApiClient.
    Mendukung caching TTL dan fallback yang aman.
    """
    client = FoodApiClient()
    query = request.GET.get("q", "").strip() or None
    sort = request.GET.get("sort", "").strip() or None
    results = client.get_restaurants(query=query, sort=sort)
    return JsonResponse({"restaurants": results})


@require_GET
def api_restaurant_detail(request, restaurant_id):
    """
    API JSON detail restoran beserta daftar surprise box aktif dan ulasan pelanggan.
    """
    client = FoodApiClient()
    detail = client.get_restaurant_detail(restaurant_id)
    if detail is None:
        return JsonResponse({"error": "Restoran tidak ditemukan."}, status=404)
    return JsonResponse({"restaurant": detail})


def api_surprise_boxes(request):
    """
    API JSON paket surprise box menggunakan FoodApiClient.
    Mendukung caching TTL dan fallback yang aman.
    """
    client = FoodApiClient()
    query = request.GET.get("q", "").strip() or None
    restaurant_id_raw = request.GET.get("restaurant_id", "").strip()
    restaurant_id = int(restaurant_id_raw) if restaurant_id_raw.isdigit() else None
    results = client.get_surprise_boxes(restaurant_id=restaurant_id, query=query)
    return JsonResponse({"surprise_boxes": results})


def _parse_json_body(request):
    try:
        data = json.loads(request.body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, JsonResponse(
            {"status": False, "error": "Body JSON tidak valid."}, status=400
        )
    if not isinstance(data, dict):
        return None, JsonResponse(
            {"status": False, "error": "Body JSON harus berupa objek."}, status=400
        )
    return data, None


def _form_errors_response(form):
    first_error = "Data tidak valid."
    for field_errors in form.errors.values():
        if field_errors:
            first_error = str(field_errors[0])
            break
    return JsonResponse(
        {"status": False, "error": first_error, "errors": form.errors},
        status=400,
    )


def _require_partner_auth(request):
    if not request.user.is_authenticated:
        return JsonResponse(
            {"status": False, "error": "Autentikasi diperlukan."}, status=401
        )
    if not (request.user.is_partner or request.user.is_staff):
        return JsonResponse(
            {
                "status": False,
                "error": "Hanya mitra restoran yang memiliki akses ini.",
            },
            status=403,
        )
    return None


def _check_restaurant_owner(request, restaurant):
    if restaurant.owner != request.user and not request.user.is_staff:
        return JsonResponse(
            {
                "status": False,
                "error": "Kamu tidak memiliki izin mengelola restoran ini.",
            },
            status=403,
        )
    return None


@require_GET
def api_my_restaurants(request):
    """
    API JSON daftar restoran milik mitra yang sedang login beserta surprise box aktifnya.
    """
    if not request.user.is_authenticated:
        return JsonResponse(
            {"status": False, "error": "Autentikasi diperlukan."}, status=401
        )
    if not (request.user.is_partner or request.user.is_staff):
        return JsonResponse(
            {
                "status": False,
                "error": "Hanya mitra restoran yang memiliki akses ini.",
            },
            status=403,
        )

    client = FoodApiClient()
    restaurants = list(
        Restaurant.objects.filter(owner=request.user, is_active=True).prefetch_related(
            "surprise_boxes"
        )
    )
    stats_map = client._get_review_stats_map([r.id for r in restaurants])
    results = []
    for r in restaurants:
        active_boxes = [b for b in r.surprise_boxes.all() if b.is_active]
        rating_avg, review_count = stats_map.get(r.id, (0.0, 0))
        item = client._serialize_restaurant_summary(
            r, active_boxes, rating_avg=rating_avg, review_count=review_count
        )
        item["surprise_boxes"] = [client._serialize_box(b) for b in active_boxes]
        results.append(item)
    return JsonResponse({"restaurants": results})


@csrf_exempt
@require_POST
def api_create_restaurant(request):
    auth_err = _require_partner_auth(request)
    if auth_err:
        return auth_err
    data, parse_err = _parse_json_body(request)
    if parse_err:
        return parse_err

    form = RestaurantForm(data)
    if not form.is_valid():
        return _form_errors_response(form)

    restaurant = form.save(commit=False)
    restaurant.owner = request.user
    restaurant.save()
    cache.clear()
    detail = FoodApiClient().get_restaurant_detail(restaurant.id, use_cache=False)
    return JsonResponse(
        {
            "status": True,
            "message": f"Restoran '{restaurant.nama}' berhasil ditambahkan.",
            "restaurant": detail,
        },
        status=201,
    )


@csrf_exempt
@require_POST
def api_edit_restaurant(request, restaurant_id):
    auth_err = _require_partner_auth(request)
    if auth_err:
        return auth_err
    restaurant = Restaurant.objects.filter(id=restaurant_id, is_active=True).first()
    if not restaurant:
        return JsonResponse(
            {"status": False, "error": "Restoran tidak ditemukan."}, status=404
        )
    owner_err = _check_restaurant_owner(request, restaurant)
    if owner_err:
        return owner_err

    data, parse_err = _parse_json_body(request)
    if parse_err:
        return parse_err

    form = RestaurantForm(data, instance=restaurant)
    if not form.is_valid():
        return _form_errors_response(form)

    form.save()
    cache.clear()
    detail = FoodApiClient().get_restaurant_detail(restaurant.id, use_cache=False)
    return JsonResponse(
        {
            "status": True,
            "message": f"Informasi restoran '{restaurant.nama}' berhasil diperbarui.",
            "restaurant": detail,
        }
    )


@csrf_exempt
@require_POST
def api_delete_restaurant(request, restaurant_id):
    auth_err = _require_partner_auth(request)
    if auth_err:
        return auth_err
    restaurant = Restaurant.objects.filter(id=restaurant_id, is_active=True).first()
    if not restaurant:
        return JsonResponse(
            {"status": False, "error": "Restoran tidak ditemukan."}, status=404
        )
    owner_err = _check_restaurant_owner(request, restaurant)
    if owner_err:
        return owner_err

    restaurant.is_active = False
    restaurant.save()
    cache.clear()
    return JsonResponse(
        {
            "status": True,
            "message": f"Restoran '{restaurant.nama}' telah dihapus.",
        }
    )


@csrf_exempt
@require_POST
def api_create_surprise_box(request, restaurant_id):
    auth_err = _require_partner_auth(request)
    if auth_err:
        return auth_err
    restaurant = Restaurant.objects.filter(id=restaurant_id, is_active=True).first()
    if not restaurant:
        return JsonResponse(
            {"status": False, "error": "Restoran tidak ditemukan."}, status=404
        )
    owner_err = _check_restaurant_owner(request, restaurant)
    if owner_err:
        return owner_err

    data, parse_err = _parse_json_body(request)
    if parse_err:
        return parse_err

    form = SurpriseBoxForm(data)
    if not form.is_valid():
        return _form_errors_response(form)

    box = form.save(commit=False)
    box.restaurant = restaurant
    box.save()
    cache.clear()
    return JsonResponse(
        {
            "status": True,
            "message": f"Surprise Box '{box.nama_paket}' berhasil ditambahkan.",
            "surprise_box": FoodApiClient()._serialize_box(box),
        },
        status=201,
    )


@csrf_exempt
@require_POST
def api_edit_surprise_box(request, box_id):
    auth_err = _require_partner_auth(request)
    if auth_err:
        return auth_err
    box = (
        SurpriseBox.objects.select_related("restaurant")
        .filter(id=box_id, is_active=True, restaurant__is_active=True)
        .first()
    )
    if not box:
        return JsonResponse(
            {"status": False, "error": "Surprise Box tidak ditemukan."}, status=404
        )
    owner_err = _check_restaurant_owner(request, box.restaurant)
    if owner_err:
        return owner_err

    data, parse_err = _parse_json_body(request)
    if parse_err:
        return parse_err

    form = SurpriseBoxForm(data, instance=box)
    if not form.is_valid():
        return _form_errors_response(form)

    form.save()
    cache.clear()
    return JsonResponse(
        {
            "status": True,
            "message": f"Paket '{box.nama_paket}' berhasil diperbarui.",
            "surprise_box": FoodApiClient()._serialize_box(box),
        }
    )


@csrf_exempt
@require_POST
def api_delete_surprise_box(request, box_id):
    auth_err = _require_partner_auth(request)
    if auth_err:
        return auth_err
    box = (
        SurpriseBox.objects.select_related("restaurant")
        .filter(id=box_id, is_active=True)
        .first()
    )
    if not box:
        return JsonResponse(
            {"status": False, "error": "Surprise Box tidak ditemukan."}, status=404
        )
    owner_err = _check_restaurant_owner(request, box.restaurant)
    if owner_err:
        return owner_err

    box.is_active = False
    box.save()
    cache.clear()
    return JsonResponse(
        {
            "status": True,
            "message": f"Paket '{box.nama_paket}' telah dihapus.",
        }
    )

@login_required
@require_POST
def delete_restaurant(request, restaurant_id):
    res = get_object_or_404(Restaurant, id=restaurant_id)
    if res.owner != request.user and not request.user.is_staff:
        raise PermissionDenied("Kamu tidak memiliki izin menghapus paket ini.")

    res.is_active = False
    res.save()
    messages.success(request, f"restaurant '{res.nama_paket}' telah dihapus.")
    return redirect("food:restaurant_detail", restaurant_id=restaurant_id)


MAX_PROXY_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
PROXY_IMAGE_TIMEOUT = 5
MAX_PROXY_REDIRECTS = 2


def _validate_public_image_url(raw_url: str):
    parsed = urlparse(raw_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return "URL gambar tidak valid.", 400

    hostname = parsed.hostname.lower().rstrip(".")
    if (
        hostname == "localhost"
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        return "Host tujuan tidak diizinkan.", 403

    try:
        addr_infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return "Host gambar tidak dapat dijangkau.", 400

    if not addr_infos:
        return "Host gambar tidak memiliki alamat IP.", 400

    for info in addr_infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return "Alamat IP host tidak valid.", 403
        if (
            not ip.is_global
            or ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return "Host tujuan tidak diizinkan.", 403

    return None


@require_GET
def api_proxy_image(request):
    """
    Proxy gambar eksternal yang aman (anti-SSRF, batas 5 MB, khusus image/* selain SVG)
    untuk mengatasi pembatasan CORS pada Flutter Web.
    """
    raw_url = request.GET.get("url", "").strip()
    if not raw_url:
        return JsonResponse({"error": "Parameter url wajib diisi."}, status=400)

    current_url = raw_url
    resp = None
    for _ in range(MAX_PROXY_REDIRECTS + 1):
        validation_err = _validate_public_image_url(current_url)
        if validation_err:
            msg, code = validation_err
            return JsonResponse({"error": msg}, status=code)

        try:
            resp = requests.get(
                current_url,
                timeout=PROXY_IMAGE_TIMEOUT,
                stream=True,
                allow_redirects=False,
                headers={"User-Agent": "DibuangSayang-ImageProxy/1.0"},
            )
        except requests.RequestException:
            return JsonResponse({"error": "Gagal mengambil gambar."}, status=502)

        if resp.is_redirect or resp.is_permanent_redirect:
            location = resp.headers.get("Location")
            resp.close()
            if not location:
                return JsonResponse({"error": "Redirect gambar tidak valid."}, status=502)
            current_url = urljoin(current_url, location)
            resp = None
            continue
        break

    if resp is None:
        return JsonResponse({"error": "Terlalu banyak pengalihan gambar."}, status=502)

    try:
        if resp.status_code != 200:
            return JsonResponse({"error": "Gagal mengambil gambar."}, status=502)

        content_type = (
            resp.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        )
        if not content_type.startswith("image/") or content_type == "image/svg+xml":
            return JsonResponse(
                {"error": "URL tidak mengembalikan gambar yang valid."}, status=400
            )

        content_length = resp.headers.get("Content-Length", "").strip()
        if content_length.isdigit() and int(content_length) > MAX_PROXY_IMAGE_BYTES:
            return JsonResponse({"error": "Ukuran gambar melebihi batas 5 MB."}, status=413)

        buf = bytearray()
        for chunk in resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            buf.extend(chunk)
            if len(buf) > MAX_PROXY_IMAGE_BYTES:
                return JsonResponse(
                    {"error": "Ukuran gambar melebihi batas 5 MB."}, status=413
                )
    finally:
        resp.close()

    http_resp = HttpResponse(bytes(buf), content_type=content_type)
    http_resp["Cache-Control"] = "public, max-age=86400"
    http_resp["X-Content-Type-Options"] = "nosniff"
    http_resp["Access-Control-Allow-Origin"] = "*"
    return http_resp