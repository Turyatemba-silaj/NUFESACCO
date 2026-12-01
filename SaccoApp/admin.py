from django.apps import apps
from django.contrib import admin

for model in apps.get_containing_app_config(__name__).get_models():
    if not admin.site.is_registered(model):
        admin.site.register(model)