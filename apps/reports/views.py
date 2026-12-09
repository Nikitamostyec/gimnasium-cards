from dataclasses import asdict

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import FormView

from cards.models import Trimester
from core.mixins import HeadTeacherRequiredMixin
from .exporters import generate_import_template_xlsx, generate_trimester_report_xlsx
from .forms import StudentImportForm, TrimesterCreateForm
from .importers import commit_imported_students, parse_students_file


class StudentImportView(HeadTeacherRequiredMixin, FormView):
    """Обрабатывает загрузку и предпросмотр списка учеников из Excel или Word."""

    template_name = 'head_teacher/import_preview.html'
    form_class = StudentImportForm

    def form_valid(self, form):
        """Парсит загруженный файл, проверяет активные периоды и сохраняет результат в сессии."""
        Trimester.archive_expired()
        uploaded_file = form.cleaned_data['file']
        selected_trimester = form.cleaned_data.get('trimester')

        if uploaded_file.size > 5 * 1024 * 1024:
            form.add_error('file', 'Размер файла не должен превышать 5 МБ.')
            return self.form_invalid(form)

        valid_rows, errors = parse_students_file(
            filename=uploaded_file.name,
            file_bytes=uploaded_file.read(),
        )

        active_trimester = Trimester.objects.filter(
            is_active=True, period_type=Trimester.PeriodType.TRIMESTER
        ).first()
        active_semester = Trimester.objects.filter(
            is_active=True, period_type=Trimester.PeriodType.SEMESTER
        ).first()

        if selected_trimester is None:
            has_junior = any(row.grade_num < 10 for row in valid_rows)
            has_senior = any(row.grade_num >= 10 for row in valid_rows)

            if has_junior and not active_trimester:
                errors.insert(
                    0,
                    'В файле есть ученики 5–9 классов, но не активирован ни один триместр. '
                    'Сначала создайте и активируйте триместр в разделе «Триместры».',
                )
            if has_senior and not active_semester:
                errors.insert(
                    0,
                    'В файле есть ученики 10–11 классов, но не активировано ни одно полугодие. '
                    'Сначала создайте и активируйте полугодие в разделе «Триместры».',
                )

        self.request.session['import_payload'] = {
            'trimester_id': selected_trimester.id if selected_trimester else None,
            'rows': [asdict(row) for row in valid_rows],
        }

        return render(
            self.request,
            self.template_name,
            {
                'form': form,
                'trimester': selected_trimester,
                'active_trimester': active_trimester,
                'active_semester': active_semester,
                'valid_rows': valid_rows,
                'errors': errors,
                'preview_mode': True,
            },
        )


class StudentImportConfirmView(HeadTeacherRequiredMixin, View):
    """Подтверждает и записывает проверенные данные импорта в базу данных."""

    def get(self, request, *args, **kwargs):
        raise PermissionDenied('Прямой доступ к подтверждению импорта запрещён.')

    def post(self, request, *args, **kwargs):
        """Извлекает распарсенные строки из сессии и создает карты ученикам."""
        payload = request.session.pop('import_payload', None)
        if not payload or not payload.get('rows'):
            messages.error(request, 'Нет данных для импорта. Загрузите файл заново.')
            return redirect('reports:import_students')

        trimester_id = payload.get('trimester_id')
        selected_trimester = (
            get_object_or_404(Trimester, id=trimester_id) if trimester_id else None
        )

        try:
            count = commit_imported_students(
                parsed_rows=payload['rows'],
                selected_trimester=selected_trimester,
            )
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect('reports:manage_trimesters')

        messages.success(
            request,
            f'Успешно обработано записей: {count}. Карты распределены по учебным периодам.',
        )
        return redirect('cards:head_dashboard')


class ExportTrimesterReportView(HeadTeacherRequiredMixin, View):
    """Формирует и отдает на скачивание Excel-отчет за выбранный или все активные периоды."""

    def get(self, request, *args, **kwargs):
        """Генерирует файл .xlsx по всем активным периодам (триместр + полугодие) или по указанному ID."""
        Trimester.archive_expired()
        trimester_id = request.GET.get('trimester_id')
        if trimester_id:
            if not str(trimester_id).isdigit():
                raise Http404('Некорректный идентификатор периода.')
            periods = [get_object_or_404(Trimester, id=int(trimester_id))]
            filename = f'report_period_{periods[0].id}.xlsx'
        else:
            periods = list(Trimester.objects.filter(is_active=True))
            filename = 'report_active_periods.xlsx'

        if not periods:
            messages.error(request, 'Не найдены активные периоды для выгрузки отчета.')
            return redirect('cards:head_dashboard')

        xlsx_bytes = generate_trimester_report_xlsx(periods)
        response = HttpResponse(
            xlsx_bytes,
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response


class TrimesterManageView(HeadTeacherRequiredMixin, FormView):
    """Позволяет завучу создавать новые триместры и полугодия и переключать активные."""

    template_name = 'head_teacher/trimesters.html'
    form_class = TrimesterCreateForm

    def get_context_data(self, **kwargs):
        """Передает список всех триместров и полугодий в шаблон, предварительно архивируя истекшие."""
        Trimester.archive_expired()
        context = super().get_context_data(**kwargs)
        context['trimesters'] = Trimester.objects.all()
        return context

    def form_valid(self, form):
        """Сохраняет новый период."""
        trimester = form.save()
        messages.success(
            self.request,
            f'Период «{trimester.name}» ({trimester.get_period_type_display()}) создан.',
        )
        return redirect('reports:manage_trimesters')


class TrimesterActivateView(HeadTeacherRequiredMixin, View):
    """Переключает активный триместр или полугодие."""

    def get(self, request, *args, **kwargs):
        raise PermissionDenied('Прямой доступ к активации периода запрещён.')

    def post(self, request, pk: int, *args, **kwargs):
        """Делает выбранный период активным в своей параллели."""
        trimester = get_object_or_404(Trimester, id=pk)
        trimester.is_active = True
        trimester.save()
        messages.success(
            request,
            f'Активный период изменен на «{trimester.name}» ({trimester.get_period_type_display()}).',
        )
        return redirect('reports:manage_trimesters')


class TrimesterArchiveView(HeadTeacherRequiredMixin, View):
    """Переводит активный триместр или полугодие в архив."""

    def get(self, request, *args, **kwargs):
        raise PermissionDenied('Прямой доступ к архивации периода запрещён.')

    def post(self, request, pk: int, *args, **kwargs):
        """Снимает флаг активности с выбранного периода."""
        trimester = get_object_or_404(Trimester, id=pk)
        trimester.is_active = False
        trimester.save(update_fields=['is_active'])
        messages.info(
            request,
            f'Период «{trimester.name}» ({trimester.get_period_type_display()}) переведён в архив.',
        )
        return redirect('reports:manage_trimesters')


class DownloadImportTemplateView(HeadTeacherRequiredMixin, View):
    """Отдаёт готовый пустой шаблон .xlsx для импорта списков учеников."""

    def get(self, request, *args, **kwargs):
        xlsx_bytes = generate_import_template_xlsx()
        response = HttpResponse(
            xlsx_bytes,
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = 'attachment; filename="shablon_import_gim16.xlsx"'
        return response
