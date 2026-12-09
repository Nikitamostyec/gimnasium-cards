from django import forms

from cards.models import Trimester


class StudentImportForm(forms.Form):
    """Форма загрузки файла Excel или Word со списком обладателей карт."""

    trimester = forms.ModelChoiceField(
        label='Учебный триместр / полугодие',
        queryset=Trimester.objects.filter(is_active=True),
        required=False,
        empty_label='Автоматически (5–9 кл. → триместр, 10–11 кл. → полугодие)',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    file = forms.FileField(
        label='Файл со списком (.xlsx или .docx)',
        widget=forms.FileInput(
            attrs={
                'class': 'form-control',
                'accept': '.xlsx,.docx',
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        Trimester.archive_expired()
        active_qs = Trimester.objects.filter(is_active=True)
        self.fields['trimester'].queryset = active_qs
        if not active_qs.exists():
            self.fields['trimester'].empty_label = (
                '⚠️ Нет активных периодов (сначала активируйте в разделе «Триместры»)'
            )


class TrimesterCreateForm(forms.ModelForm):
    """Форма создания нового учебного периода (триместра или полугодия)."""

    class Meta:
        model = Trimester
        fields = ['period_type', 'name', 'start_date', 'end_date', 'is_active']
        widgets = {
            'period_type': forms.Select(attrs={'class': 'form-select'}),
            'name': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': 'Например: 1 полугодие 2026/2027 или 2 триместр',
                }
            ),
            'start_date': forms.DateInput(
                attrs={'class': 'form-control', 'type': 'date'}
            ),
            'end_date': forms.DateInput(
                attrs={'class': 'form-control', 'type': 'date'}
            ),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def clean(self) -> dict:
        cleaned_data = super().clean()
        start_date = cleaned_data.get('start_date')
        end_date = cleaned_data.get('end_date')
        if start_date and end_date and end_date < start_date:
            self.add_error('end_date', 'Дата окончания не может быть раньше даты начала.')
        return cleaned_data
