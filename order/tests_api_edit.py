from accounts.models import User

from .models import Order
from .tests_api import ApiTest


class OrderEditDeleteApiTest(ApiTest):
    def setUp(self):
        super().setUp()
        self.order_id = self.make_order()["id"]

    def url(self, action):
        return f"/api/order/orders/{self.order_id}/{action}/"

    def stok(self):
        self.box.refresh_from_db()
        return self.box.stok

    def test_change_quantity_adjusts_stock(self):
        response = self.post(self.url("ubah"), {"jumlah": 3})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["jumlah"], 3)
        self.assertEqual(self.stok(), 2)
        self.assertEqual(self.post(self.url("ubah"), {"jumlah": 1}).status_code, 200)
        self.assertEqual(self.stok(), 4)

    def test_change_quantity_rejects_invalid_requests(self):
        self.assertEqual(self.post(self.url("ubah"), {"jumlah": 0}).status_code, 400)
        self.assertEqual(self.post(self.url("ubah"), {"jumlah": 4}).status_code, 400)
        self.box.stok = 0
        self.box.save()
        self.assertEqual(self.post(self.url("ubah"), {"jumlah": 3}).status_code, 400)
        self.assertEqual(Order.objects.get(pk=self.order_id).jumlah, 2)
        Order.objects.filter(pk=self.order_id).update(status=Order.Status.CONFIRMED)
        self.assertEqual(self.post(self.url("ubah"), {"jumlah": 1}).status_code, 400)

    def test_delete_only_cancelled_or_expired(self):
        for status in [Order.Status.PENDING, Order.Status.CONFIRMED, Order.Status.COMPLETED]:
            Order.objects.filter(pk=self.order_id).update(status=status)
            self.assertEqual(self.post(self.url("hapus")).status_code, 400)
        Order.objects.filter(pk=self.order_id).update(status=Order.Status.CANCELLED)
        self.assertEqual(self.post(self.url("hapus")).status_code, 200)
        self.assertFalse(Order.objects.filter(pk=self.order_id).exists())

    def test_only_buyer_owner_may_edit_or_delete(self):
        other = User.objects.create_user(username="buyer2", password="pass12345")
        self.client.force_login(other)
        self.assertEqual(self.post(self.url("ubah"), {"jumlah": 1}).status_code, 404)
        self.client.force_login(self.seller)
        self.assertEqual(self.post(self.url("ubah"), {"jumlah": 1}).status_code, 403)
        self.assertEqual(self.post(self.url("hapus")).status_code, 403)
