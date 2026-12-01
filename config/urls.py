from django.contrib import admin
from django.urls import path

from finance import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("import/", views.import_view, name="import"),
    path("documents/new/", views.generate_document, name="generate_document"),
    path("reports/quarter/", views.quarter_report, name="quarter_report"),
    path("reports/donations/", views.donations_report, name="donations_report"),
    path("media/<path:path>", views.protected_media, name="media"),
    path("admin/", admin.site.urls),
]
