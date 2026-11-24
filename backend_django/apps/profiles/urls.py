from django.urls import path

from apps.profiles.views import MyProfileView


urlpatterns = [path("me/", MyProfileView.as_view(), name="my-profile")]
