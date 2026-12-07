import datetime
import io
import json
import socket
import urllib.error
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from food.api_client import FoodApiClient
from food.models import Restaurant, SurpriseBox


class FoodModelTest(TestCase):
    def setUp(self):
        self.partner = User.objects.create_user(
            username="mitra1", password="password123", role="partner"
        )
        self.restaurant = Restaurant.objects.create(
            owner=self.partner,
            nama="Warung Berkah",
            alamat="Jl. Margonda Raya No. 1",
            lat=-6.368,
            lng=106.832,
            jam_buka=datetime.time(8, 0),
            jam_tutup=datetime.time(21, 0),
        )

    def test_restaurant_str(self):
        self.assertEqual(str(self.restaurant), "Warung Berkah")
        self.assertTrue(self.restaurant.is_active)

    def test_surprise_box_diskon_persen(self):
        box = SurpriseBox.objects.create(
            restaurant=self.restaurant,
            nama_paket="Paket Hemat Nasi",
            harga_normal=30000,
            harga_diskon=15000,
            stok=5,
        )
        self.assertEqual(box.diskon_persen, 50)
        self.assertIn("Paket Hemat Nasi", str(box))


class FoodViewsTest(TestCase):
    def setUp(self):
        cache.clear()
        self.partner = User.objects.create_user(
            username="mitra1", password="password123", role="partner"
        )
        self.other_user = User.objects.create_user(
            username="buyer1", password="password123", role="buyer"
        )
        self.restaurant = Restaurant.objects.create(
            owner=self.partner,
            nama="Bistro Kenari",
            alamat="Jl. Akses UI",
            jam_buka=datetime.time(9, 0),
            jam_tutup=datetime.time(20, 0),
        )
        self.box = SurpriseBox.objects.create(
            restaurant=self.restaurant,
            nama_paket="Paket Roti Spesial",
            harga_normal=40000,
            harga_diskon=20000,
            stok=3,
        )

    def tearDown(self):
        cache.clear()

    def test_food_list_status_code(self):
        response = self.client.get(reverse("food:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Paket Roti Spesial")

    def test_food_list_search(self):
        response = self.client.get(reverse("food:list") + "?q=Kenari")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Bistro Kenari")

        response_empty = self.client.get(reverse("food:list") + "?q=TidakAdaPasti")
        self.assertEqual(response_empty.status_code, 200)
        self.assertContains(response_empty, "Tidak ada paket Surprise Box")

    def test_restaurant_detail(self):
        response = self.client.get(reverse("food:restaurant_detail", args=[self.restaurant.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Bistro Kenari")
        self.assertContains(response, "Paket Roti Spesial")

    def test_restaurant_detail_caps_quantity_like_checkout(self):
        SurpriseBox.objects.filter(restaurant=self.restaurant).update(stok=9)
        response = self.client.get(reverse("food:restaurant_detail", args=[self.restaurant.id]))
        self.assertEqual(response.context["max_per_order"], 3)
        self.assertContains(response, "maks. 3/pesanan")
        self.assertContains(response, "Math.min(parseInt(card.dataset.stock, 10) || 1, 3)")

    def test_restaurant_detail_not_found(self):
        response = self.client.get(reverse("food:restaurant_detail", args=[999999]))
        self.assertEqual(response.status_code, 404)

    def test_create_restaurant_requires_login(self):
        response = self.client.get(reverse("food:create_restaurant"))
        self.assertEqual(response.status_code, 302)

    def test_buyer_cannot_create_restaurant(self):
        self.client.login(username="buyer1", password="password123")
        response = self.client.get(reverse("food:create_restaurant"))
        self.assertEqual(response.status_code, 403)

    def test_create_restaurant_success(self):
        self.client.login(username="mitra1", password="password123")
        response = self.client.post(
            reverse("food:create_restaurant"),
            {
                "nama": "Resto Baru",
                "alamat": "Jl. Baru No. 12",
                "lat": -6.37,
                "lng": 106.83,
                "jam_buka": "08:00",
                "jam_tutup": "21:00",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Restaurant.objects.filter(nama="Resto Baru").exists())

    def test_create_surprise_box_success(self):
        self.client.login(username="mitra1", password="password123")
        response = self.client.post(
            reverse("food:create_surprise_box", args=[self.restaurant.id]),
            {
                "nama_paket": "Paket Sarapan",
                "harga_normal": 25000,
                "harga_diskon": 12500,
                "stok": 4,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(SurpriseBox.objects.filter(nama_paket="Paket Sarapan").exists())

    def test_delete_surprise_box_forbidden_for_other_user(self):
        self.client.login(username="buyer1", password="password123")
        response = self.client.post(reverse("food:delete_surprise_box", args=[self.box.id]))
        self.assertEqual(response.status_code, 403)
        self.box.refresh_from_db()
        self.assertTrue(self.box.is_active)

    def test_api_restaurants(self):
        response = self.client.get(reverse("food:api_restaurants"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("restaurants", data)
        self.assertTrue(any(r["nama"] == "Bistro Kenari" for r in data["restaurants"]))

    def test_api_surprise_boxes(self):
        response = self.client.get(reverse("food:api_surprise_boxes"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("surprise_boxes", data)
        self.assertTrue(any(b["nama_paket"] == "Paket Roti Spesial" for b in data["surprise_boxes"]))


class FoodApiClientTest(TestCase):
    def setUp(self):
        cache.clear()
        self.client_wrapper = FoodApiClient(timeout=2.0, cache_ttl=60)
        self.partner = User.objects.create_user(
            username="mitra_api", password="password123", role="partner"
        )
        self.restaurant = Restaurant.objects.create(
            owner=self.partner,
            nama="Cafe API Test",
            alamat="Jl. Sudirman No. 10",
            lat=-6.21,
            lng=106.82,
            jam_buka=datetime.time(7, 30),
            jam_tutup=datetime.time(22, 0),
        )
        self.box = SurpriseBox.objects.create(
            restaurant=self.restaurant,
            nama_paket="Surprise Box Kopi",
            harga_normal=50000,
            harga_diskon=25000,
            stok=10,
        )

    def tearDown(self):
        cache.clear()

    # --- Skenario API Berhasil ---
    def test_get_restaurants_success_and_cache(self):
        """Memastikan data restoran diambil dari model database dan disimpan dalam cache."""
        res1 = self.client_wrapper.get_restaurants()
        self.assertEqual(len(res1), 1)
        self.assertEqual(res1[0]["nama"], "Cafe API Test")
        self.assertEqual(res1[0]["lat"], -6.21)

        # Cek apakah tersimpan di cache
        cached_data = cache.get("food:restaurants:q_all")
        self.assertIsNotNone(cached_data)
        self.assertEqual(cached_data[0]["nama"], "Cafe API Test")

        # Pemanggilan kedua membaca cache
        res2 = self.client_wrapper.get_restaurants()
        self.assertEqual(res2, cached_data)

    def test_get_surprise_boxes_filtered(self):
        """Memastikan filter query dan restaurant_id berfungsi pada API client."""
        boxes = self.client_wrapper.get_surprise_boxes(
            restaurant_id=self.restaurant.id, query="Kopi"
        )
        self.assertEqual(len(boxes), 1)
        self.assertEqual(boxes[0]["nama_paket"], "Surprise Box Kopi")

        # Query tidak cocok mengembalikan list kosong
        empty_boxes = self.client_wrapper.get_surprise_boxes(query="NonExistentItem")
        self.assertEqual(empty_boxes, [])

    def test_get_restaurant_detail_success(self):
        """Memastikan detail satu restoran dikembalikan dengan benar."""
        detail = self.client_wrapper.get_restaurant_detail(self.restaurant.id)
        self.assertIsNotNone(detail)
        self.assertEqual(detail["nama"], "Cafe API Test")

        # Restoran tidak ada mengembalikan None
        not_found = self.client_wrapper.get_restaurant_detail(999999)
        self.assertIsNone(not_found)

    @patch("urllib.request.urlopen")
    def test_fetch_url_success_and_cache(self, mock_urlopen):
        """Skenario sukses HTTP request: parsing JSON 200 OK dan caching."""
        mock_response = MagicMock()
        mock_response.getcode.return_value = 200
        mock_response.read.return_value = json.dumps({"status": "ok", "items": [1, 2]}).encode("utf-8")
        mock_urlopen.return_value.__enter__.return_value = mock_response

        url = "https://api.dibuangsayang.local/v1/test"
        result = self.client_wrapper.fetch_url(url, timeout=3.0)

        self.assertFalse(result["fallback"])
        self.assertEqual(result["status_code"], 200)
        self.assertEqual(result["data"]["status"], "ok")
        self.assertIsNone(result["error"])

        # Panggilan kedua harus membaca dari cache
        cached_result = self.client_wrapper.fetch_url(url)
        self.assertTrue(cached_result["from_cache"])
        self.assertEqual(cached_result["data"]["status"], "ok")

    # --- Skenario API Gagal & Fallback ---
    @patch("urllib.request.urlopen")
    def test_fetch_url_timeout_triggers_fallback(self, mock_urlopen):
        """Skenario gagal Timeout: memicu fallback aman tanpa error 500."""
        mock_urlopen.side_effect = socket.timeout("Request timed out")

        url = "https://api.dibuangsayang.local/v1/slow"
        result = self.client_wrapper.fetch_url(url, timeout=1.0)

        self.assertTrue(result["fallback"])
        self.assertEqual(result["status_code"], 504)
        self.assertEqual(result["error"], "timeout")
        self.assertEqual(result["data"], {})

    @patch("urllib.request.urlopen")
    def test_fetch_url_http_error_triggers_fallback(self, mock_urlopen):
        """Skenario gagal HTTP 500: menangani error dan mengembalikan fallback."""
        err = urllib.error.HTTPError(
            url="https://api.dibuangsayang.local/v1/error",
            code=500,
            msg="Internal Server Error",
            hdrs={},
            fp=io.BytesIO(b"server error"),
        )
        mock_urlopen.side_effect = err

        url = "https://api.dibuangsayang.local/v1/error"
        result = self.client_wrapper.fetch_url(url)

        self.assertTrue(result["fallback"])
        self.assertEqual(result["status_code"], 500)
        self.assertIn("Internal Server Error", result["error"])

    @patch("urllib.request.urlopen")
    def test_fetch_url_network_error_triggers_fallback(self, mock_urlopen):
        """Skenario gagal koneksi jaringan: mengembalikan fallback aman."""
        mock_urlopen.side_effect = urllib.error.URLError("Connection refused")

        url = "https://api.dibuangsayang.local/v1/down"
        result = self.client_wrapper.fetch_url(url)

        self.assertTrue(result["fallback"])
        self.assertEqual(result["status_code"], 503)
        self.assertEqual(result["error"], "Connection refused")

    @patch("food.api_client.Restaurant.objects.filter")
    def test_get_restaurants_db_error_triggers_fallback(self, mock_filter):
        """Skenario gagal query database: menangkap exception dan mengembalikan fallback list kosong."""
        mock_filter.side_effect = Exception("Database connection failure")

        result = self.client_wrapper.get_restaurants(use_cache=False)
        self.assertEqual(result, [])


class FoodDatabaseExclusivityTest(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_empty_database_shows_empty_state_without_json_fallback(self):
        """
        Memastikan jika database kosong dari SurpriseBox/Restaurant,
        halaman food_list menampilkan empty state murni dari database,
        TIDAK membaca file dummy_data.json.
        """
        self.assertEqual(Restaurant.objects.count(), 0)
        self.assertEqual(SurpriseBox.objects.count(), 0)

        response = self.client.get(reverse("food:list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["surprise_boxes"]), 0)
        self.assertEqual(response.context["total_restaurants"], 0)
        self.assertContains(response, "Tidak ada paket Surprise Box yang ditemukan")

    def test_empty_database_api_returns_empty_list(self):
        """
        Memastikan endpoint API JSON mengembalikan list kosong jika database kosong,
        bukan data dari file JSON.
        """
        res_rest = self.client.get(reverse("food:api_restaurants"))
        self.assertEqual(res_rest.status_code, 200)
        self.assertEqual(res_rest.json(), {"restaurants": []})

        res_box = self.client.get(reverse("food:api_surprise_boxes"))
        self.assertEqual(res_box.status_code, 200)
        self.assertEqual(res_box.json(), {"surprise_boxes": []})


class SeedFoodCommandTest(TestCase):
    def test_seed_assigns_demo_owner_and_if_empty_skips(self):
        from django.core.management import call_command

        call_command("seed_food", stdout=io.StringIO())
        owner = User.objects.get(username="mitra_demo")
        self.assertFalse(owner.has_usable_password())
        self.assertTrue(Restaurant.objects.exists())
        self.assertFalse(Restaurant.objects.exclude(owner=owner).exists())

        Restaurant.objects.filter(pk=Restaurant.objects.first().pk).update(nama="Diubah")
        call_command("seed_food", "--if-empty", stdout=io.StringIO())
        self.assertTrue(Restaurant.objects.filter(nama="Diubah").exists())


    def test_reset_sequences_command(self):
        from django.core.management import call_command
        out = io.StringIO()
        call_command("reset_sequences", stdout=out)
        self.assertIn("No sequence reset needed", out.getvalue())

    def test_reset_sequences_command_executes_sql(self):
        from django.core.management import call_command
        out = io.StringIO()
        mock_cursor = MagicMock()
        mock_cursor.__enter__.return_value = mock_cursor
        with patch("django.db.connection.ops.sequence_reset_sql", return_value=["SELECT 1;"]):
            with patch("django.db.connection.cursor", return_value=mock_cursor):
                call_command("reset_sequences", stdout=out)
                self.assertIn("Successfully reset PostgreSQL sequences", out.getvalue())
                mock_cursor.execute.assert_called_once_with("SELECT 1;")

    def test_restaurant_form_image_url_helpers(self):
        from food.forms import RestaurantForm
        form = RestaurantForm(data={
            "nama": "Warung Test",
            "alamat": "Jl. Margonda No. 1",
            "image_url": "i.pinimg.com/736x/test.jpg"
        })
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["image_url"], "https://i.pinimg.com/736x/test.jpg")

        form_pin = RestaurantForm(data={
            "nama": "Warung Test Pin",
            "alamat": "Jl. Margonda No. 1",
            "image_url": "https://pinterest.com/pin/123456789/"
        })
        self.assertFalse(form_pin.is_valid())
        self.assertIn("image_url", form_pin.errors)

        # Test base64 data URI direct upload
        b64_sample = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/2wBD..."
        form_b64 = RestaurantForm(data={
            "nama": "Warung Test B64",
            "alamat": "Jl. Margonda No. 1",
            "image_url": b64_sample
        })
        self.assertTrue(form_b64.is_valid())
        self.assertEqual(form_b64.cleaned_data["image_url"], b64_sample)

    def test_surprise_box_form_image_url_helpers(self):
        from food.forms import SurpriseBoxForm
        form = SurpriseBoxForm(data={
            "nama_paket": "Box Test",
            "harga_normal": 50000,
            "harga_diskon": 25000,
            "stok": 5,
            "image_url": "i.pinimg.com/736x/box.jpg"
        })
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["image_url"], "https://i.pinimg.com/736x/box.jpg")

        # Test base64 data URI direct upload for surprise box
        b64_sample = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/2wBD..."
        form_box_b64 = SurpriseBoxForm(data={
            "nama_paket": "Box Test B64",
            "harga_normal": 50000,
            "harga_diskon": 25000,
            "stok": 5,
            "image_url": b64_sample
        })
        self.assertTrue(form_box_b64.is_valid())
        self.assertEqual(form_box_b64.cleaned_data["image_url"], b64_sample)


class FoodMobileApiTest(TestCase):
    def setUp(self):
        cache.clear()
        self.partner = User.objects.create_user(
            username="mitra_mobile", password="password123", role="partner"
        )
        self.other_partner = User.objects.create_user(
            username="mitra_lain", password="password123", role="partner"
        )
        self.buyer = User.objects.create_user(
            username="buyer_mobile", password="password123", role="buyer"
        )
        self.resto_a = Restaurant.objects.create(
            owner=self.partner,
            nama="Bakery Senopati",
            alamat="Jl. Senopati No. 1",
            jam_buka=datetime.time(8, 0),
            jam_tutup=datetime.time(21, 0),
        )
        self.resto_b = Restaurant.objects.create(
            owner=self.other_partner,
            nama="Bento Blok M",
            alamat="Jl. Melawai No. 2",
            jam_buka=datetime.time(10, 0),
            jam_tutup=datetime.time(22, 0),
        )
        self.box_a1 = SurpriseBox.objects.create(
            restaurant=self.resto_a,
            nama_paket="Pastry Box",
            harga_normal=100000,
            harga_diskon=35000,
            stok=2,
        )
        self.box_a2 = SurpriseBox.objects.create(
            restaurant=self.resto_a,
            nama_paket="Croissant Pack",
            harga_normal=80000,
            harga_diskon=40000,
            stok=3,
        )
        self.box_b1 = SurpriseBox.objects.create(
            restaurant=self.resto_b,
            nama_paket="Bento Hemat",
            harga_normal=50000,
            harga_diskon=25000,
            stok=10,
        )

    def tearDown(self):
        cache.clear()

    def test_api_restaurants_summary_search_and_sort(self):
        from order.models import Order
        from review.models import Review

        completed_order = Order.objects.create(
            pembeli=self.buyer,
            surprise_box=self.box_a1,
            jumlah=1,
            harga_satuan=self.box_a1.harga_diskon,
            status=Order.Status.COMPLETED,
            kode_pickup="DS-REV01",
        )
        Review.objects.create(
            order=completed_order,
            rating=5,
            comment="Rotinya masih hangat dan enak!",
        )

        res = self.client.get(reverse("food:api_restaurants"))
        self.assertEqual(res.status_code, 200)
        restaurants = res.json()["restaurants"]
        self.assertEqual(len(restaurants), 2)

        bakery = next(r for r in restaurants if r["id"] == self.resto_a.id)
        self.assertEqual(bakery["jumlah_paket"], 2)
        self.assertEqual(bakery["total_stok"], 5)
        self.assertEqual(bakery["harga_diskon_min"], 35000.0)
        self.assertEqual(bakery["harga_normal_min"], 100000.0)
        self.assertEqual(bakery["diskon_persen_max"], 65)
        self.assertEqual(bakery["rating_avg"], 5.0)
        self.assertEqual(bakery["review_count"], 1)

        # Search matching box name
        res_search = self.client.get(reverse("food:api_restaurants") + "?q=Croissant")
        self.assertEqual(len(res_search.json()["restaurants"]), 1)
        self.assertEqual(res_search.json()["restaurants"][0]["id"], self.resto_a.id)

        # Sort by harga ascending
        res_harga = self.client.get(reverse("food:api_restaurants") + "?sort=harga")
        self.assertEqual(res_harga.json()["restaurants"][0]["id"], self.resto_b.id)

        # Sort by stok descending
        res_stok = self.client.get(reverse("food:api_restaurants") + "?sort=stok")
        self.assertEqual(res_stok.json()["restaurants"][0]["id"], self.resto_b.id)

        # Sort by rating descending
        res_rating = self.client.get(reverse("food:api_restaurants") + "?sort=rating")
        self.assertEqual(res_rating.json()["restaurants"][0]["id"], self.resto_a.id)

    def test_api_restaurant_detail_success_and_not_found(self):
        from order.models import Order
        from review.models import Review

        completed_order = Order.objects.create(
            pembeli=self.buyer,
            surprise_box=self.box_a1,
            jumlah=1,
            harga_satuan=self.box_a1.harga_diskon,
            status=Order.Status.COMPLETED,
            kode_pickup="DS-REV02",
        )
        Review.objects.create(
            order=completed_order,
            rating=4,
            comment="Pelayanan ramah dan cepat.",
        )

        res = self.client.get(
            reverse("food:api_restaurant_detail", args=[self.resto_a.id])
        )
        self.assertEqual(res.status_code, 200)
        detail = res.json()["restaurant"]
        self.assertEqual(detail["nama"], "Bakery Senopati")
        self.assertEqual(len(detail["surprise_boxes"]), 2)
        self.assertEqual(len(detail["reviews"]), 1)
        self.assertEqual(detail["reviews"][0]["reviewer"], "buyer_mobile")
        self.assertEqual(detail["reviews"][0]["rating"], 4)

        res_404 = self.client.get(
            reverse("food:api_restaurant_detail", args=[999999])
        )
        self.assertEqual(res_404.status_code, 404)

    def test_api_my_restaurants_permissions(self):
        url = reverse("food:api_my_restaurants")
        self.assertEqual(self.client.get(url).status_code, 401)

        self.client.login(username="buyer_mobile", password="password123")
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.login(username="mitra_mobile", password="password123")
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        my_list = res.json()["restaurants"]
        self.assertEqual(len(my_list), 1)
        self.assertEqual(my_list[0]["id"], self.resto_a.id)
        self.assertEqual(len(my_list[0]["surprise_boxes"]), 2)

    def test_api_partner_crud_restaurants_and_boxes(self):
        create_resto_url = reverse("food:api_create_restaurant")

        # Unauthenticated -> 401
        res_unauth = self.client.post(
            create_resto_url,
            data=json.dumps({"nama": "X", "alamat": "Y"}),
            content_type="application/json",
        )
        self.assertEqual(res_unauth.status_code, 401)

        # Buyer -> 403
        self.client.login(username="buyer_mobile", password="password123")
        res_buyer = self.client.post(
            create_resto_url,
            data=json.dumps({"nama": "X", "alamat": "Y"}),
            content_type="application/json",
        )
        self.assertEqual(res_buyer.status_code, 403)

        # Populate cache before mutation
        self.client.get(reverse("food:api_restaurants"))

        # Partner invalid JSON -> 400
        self.client.login(username="mitra_mobile", password="password123")
        res_bad_json = self.client.post(
            create_resto_url, data="{bad", content_type="application/json"
        )
        self.assertEqual(res_bad_json.status_code, 400)

        # Partner create restaurant -> 201
        res_create = self.client.post(
            create_resto_url,
            data=json.dumps(
                {
                    "nama": "Kopi Nusantara",
                    "alamat": "Jl. Kemang No. 5",
                    "jam_buka": "07:00",
                    "jam_tutup": "21:00",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(res_create.status_code, 201)
        new_resto_id = res_create.json()["restaurant"]["id"]

        # Cache invalidated so new restaurant appears immediately
        all_restos = self.client.get(reverse("food:api_restaurants")).json()["restaurants"]
        self.assertTrue(any(r["id"] == new_resto_id for r in all_restos))

        # Other partner cannot edit -> 403
        self.client.login(username="mitra_lain", password="password123")
        res_forbidden_edit = self.client.post(
            reverse("food:api_edit_restaurant", args=[new_resto_id]),
            data=json.dumps({"nama": "Hack", "alamat": "Hack"}),
            content_type="application/json",
        )
        self.assertEqual(res_forbidden_edit.status_code, 403)

        # Owner edits restaurant -> 200
        self.client.login(username="mitra_mobile", password="password123")
        res_edit = self.client.post(
            reverse("food:api_edit_restaurant", args=[new_resto_id]),
            data=json.dumps({"nama": "Kopi Nusantara Baru", "alamat": "Jl. Kemang No. 9"}),
            content_type="application/json",
        )
        self.assertEqual(res_edit.status_code, 200)
        self.assertEqual(res_edit.json()["restaurant"]["nama"], "Kopi Nusantara Baru")

        # Validation error on box create (harga_diskon > harga_normal) -> 400
        create_box_url = reverse("food:api_create_surprise_box", args=[new_resto_id])
        res_bad_box = self.client.post(
            create_box_url,
            data=json.dumps(
                {
                    "nama_paket": "Paket Invalid",
                    "harga_normal": 20000,
                    "harga_diskon": 30000,
                    "stok": 5,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(res_bad_box.status_code, 400)

        # Valid create surprise box -> 201
        res_box = self.client.post(
            create_box_url,
            data=json.dumps(
                {
                    "nama_paket": "Paket Kopi Sore",
                    "harga_normal": 40000,
                    "harga_diskon": 20000,
                    "stok": 4,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(res_box.status_code, 201)
        new_box_id = res_box.json()["surprise_box"]["id"]

        # Edit surprise box -> 200
        res_box_edit = self.client.post(
            reverse("food:api_edit_surprise_box", args=[new_box_id]),
            data=json.dumps(
                {
                    "nama_paket": "Paket Kopi Malam",
                    "harga_normal": 40000,
                    "harga_diskon": 15000,
                    "stok": 6,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(res_box_edit.status_code, 200)
        self.assertEqual(res_box_edit.json()["surprise_box"]["stok"], 6)

        # Soft-delete surprise box -> 200
        res_box_del = self.client.post(
            reverse("food:api_delete_surprise_box", args=[new_box_id]),
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(res_box_del.status_code, 200)
        self.assertFalse(SurpriseBox.objects.get(id=new_box_id).is_active)

        # Soft-delete restaurant -> 200
        res_del = self.client.post(
            reverse("food:api_delete_restaurant", args=[new_resto_id]),
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(res_del.status_code, 200)
        self.assertFalse(Restaurant.objects.get(id=new_resto_id).is_active)

    def test_api_proxy_image_validation_and_ssrf_protection(self):
        proxy_url = reverse("food:api_proxy_image")

        # Missing url -> 400
        self.assertEqual(self.client.get(proxy_url).status_code, 400)

        # Non-http scheme -> 400
        self.assertEqual(
            self.client.get(proxy_url, {"url": "file:///etc/passwd"}).status_code,
            400,
        )

        # Localhost / loopback / link-local -> 403
        for blocked in (
            "http://localhost/a.jpg",
            "http://127.0.0.1/a.jpg",
            "http://169.254.169.254/latest/meta-data",
        ):
            self.assertEqual(
                self.client.get(proxy_url, {"url": blocked}).status_code, 403
            )

    @patch("food.views.requests.get")
    @patch("food.views.socket.getaddrinfo")
    def test_api_proxy_image_content_type_size_and_success(
        self, mock_getaddrinfo, mock_requests_get
    ):
        proxy_url = reverse("food:api_proxy_image")
        mock_getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))
        ]

        # Non-image HTML -> 400
        html_resp = MagicMock(
            status_code=200,
            is_redirect=False,
            is_permanent_redirect=False,
            headers={"Content-Type": "text/html; charset=utf-8"},
        )
        mock_requests_get.return_value = html_resp
        self.assertEqual(
            self.client.get(proxy_url, {"url": "https://example.com/page"}).status_code,
            400,
        )

        # SVG rejected -> 400
        svg_resp = MagicMock(
            status_code=200,
            is_redirect=False,
            is_permanent_redirect=False,
            headers={"Content-Type": "image/svg+xml"},
        )
        mock_requests_get.return_value = svg_resp
        self.assertEqual(
            self.client.get(proxy_url, {"url": "https://example.com/x.svg"}).status_code,
            400,
        )

        # Oversized Content-Length -> 413
        big_resp = MagicMock(
            status_code=200,
            is_redirect=False,
            is_permanent_redirect=False,
            headers={
                "Content-Type": "image/jpeg",
                "Content-Length": str(6 * 1024 * 1024),
            },
        )
        mock_requests_get.return_value = big_resp
        self.assertEqual(
            self.client.get(proxy_url, {"url": "https://example.com/huge.jpg"}).status_code,
            413,
        )

        # Valid JPEG image -> 200 with security + CORS headers
        ok_resp = MagicMock(
            status_code=200,
            is_redirect=False,
            is_permanent_redirect=False,
            headers={"Content-Type": "image/jpeg", "Content-Length": "4"},
        )
        ok_resp.iter_content.return_value = [b"\xff\xd8\xff\xe0"]
        mock_requests_get.return_value = ok_resp

        res = self.client.get(proxy_url, {"url": "https://i.pinimg.com/test.jpg"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Content-Type"], "image/jpeg")
        self.assertEqual(res["X-Content-Type-Options"], "nosniff")
        self.assertEqual(res["Access-Control-Allow-Origin"], "*")
        self.assertEqual(res.content, b"\xff\xd8\xff\xe0")


