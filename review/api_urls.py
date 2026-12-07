from rest_framework.routers import DefaultRouter

from .api import ReviewViewSet

# Router membuat alamat /api/review/reviews/... otomatis dari ReviewViewSet
router = DefaultRouter()
router.register("reviews", ReviewViewSet, basename="api-review")

urlpatterns = router.urls