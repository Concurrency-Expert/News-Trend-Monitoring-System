from django.urls import path
from monitor import views

urlpatterns = [
    path("", views.overview, name="overview"),
    path("pipeline/", views.pipeline_monitor, name="pipeline_monitor"),
    path("topics/<str:topic_id>/", views.topic_detail, name="topic_detail"),
]
