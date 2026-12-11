from django.contrib import admin
from django.urls import path
from routes.views import analyze_routes

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/routes/analyze/", analyze_routes, name="analyze-routes"),
]
