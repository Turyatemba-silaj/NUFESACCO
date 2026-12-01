from django import forms
from django.apps import apps
from django.forms import modelform_factory


class SaccoModelForm(forms.ModelForm):
    """Shared widgets for SACCO data-entry forms."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for field in self.fields.values():
            if isinstance(field, forms.DateTimeField):
                field.widget = forms.DateTimeInput(
                    format="%Y-%m-%dT%H:%M:%S",
                    attrs={"type": "datetime-local", "step": "1"},
                )
            elif isinstance(field, forms.DateField):
                field.widget = forms.DateInput(
                    format="%Y-%m-%d",
                    attrs={"type": "date"},
                )


sacco_app = apps.get_containing_app_config(__name__)

__all__ = []
for model in sacco_app.get_models():
    model_form = modelform_factory(
        model,
        form=SaccoModelForm,
        fields="__all__",
    )
    model_form.__module__ = __name__
    globals()[model_form.__name__] = model_form
    __all__.append(model_form.__name__)
