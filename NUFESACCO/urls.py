"""
URL configuration for NUFESACCO project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView

urlpatterns = [
    path('admin/', admin.site.urls),
    path("members/", include("SaccoApp.urls")),
]

from django.views.generic import RedirectView

urlpatterns += [
    path(
        "details",
        RedirectView.as_view(pattern_name="sacco:member-list"),
        name="legacy-details",
    ),
    path("details/", RedirectView.as_view(pattern_name="sacco:member-list")),
]

urlpatterns += [path("operations/", include("SaccoApp.operations_urls"))]

from django.urls import include as savings_include, path as savings_path

urlpatterns += [savings_path("savings/", savings_include("SaccoApp.savings_urls"))]

urlpatterns += [
    path("", include("SaccoApp.central_urls")),
]
