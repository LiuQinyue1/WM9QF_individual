"""HTTP validation delegates shared record rules to data validators."""

from typing import Any

from django import forms
from django.core.files.uploadedfile import UploadedFile

from data_processing.validators import (
    validate_csv_item,
    validate_csv_member,
    validate_date,
    validate_item,
)

from .config import CONFIG, limit
from .domain import MAX_FILTER_COUNT, BasketRecord, FilterCriteria
from .exceptions import ValidationError as DataValidationError


class StrictForm(forms.Form):
    """Reject ambiguous repeated parameters and unknown form fields."""

    extra_fields = {"csrfmiddlewaretoken", "action", "token"}

    def clean(self) -> dict:
        """Reject unknown and repeated fields after normal field cleaning."""
        cleaned = super().clean()
        unknown = set(self.data) - set(self.fields) - self.extra_fields
        if unknown:
            raise forms.ValidationError("Unexpected form fields were submitted.")
        if hasattr(self.data, "getlist") and any(
            len(self.data.getlist(key)) > 1 for key in self.data
        ):
            raise forms.ValidationError("Repeated form fields are not allowed.")
        return cleaned


class ImportForm(StrictForm):
    """Validate dataset uploads and the selected import policy."""

    file = forms.FileField(
        label="Dataset CSV",
        widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}),
        help_text=(
            f"UTF-8, with or without BOM. Up to {limit('upload_bytes'):,} bytes, "
            f"{limit('import_rows'):,} records and "
            f"{limit('field_length'):,} characters per raw field."
        ),
    )
    date_format = forms.ChoiceField(
        choices=[
            ("%d-%m-%Y", "Day-month-year (31-12-2026)"),
            ("%Y-%m-%d", "ISO date (2026-12-31)"),
        ],
        initial=CONFIG["cleaning"]["date_format"],
    )
    duplicate_policy = forms.ChoiceField(
        choices=[
            ("preserve", "Preserve repeated observations"),
            ("drop_exact", "Remove exact normalised duplicates"),
        ],
        initial="preserve",
    )
    mode = forms.ChoiceField(
        choices=[
            ("append", "Append a new dataset"),
            ("replace", "Replace the current basket dataset"),
        ],
    )

    def clean_file(self) -> UploadedFile:
        """Require a .csv name and a size within the upload limit."""
        uploaded = self.cleaned_data["file"]
        if not uploaded.name.lower().endswith(".csv"):
            raise forms.ValidationError("Choose a .csv file. Its content will also be validated.")
        if uploaded.size > limit("upload_bytes"):
            raise forms.ValidationError("The uploaded file exceeds the configured size limit.")
        return uploaded


class FilterForm(StrictForm):
    """Describe a scope that retains complete matching baskets."""

    member_number = forms.CharField(max_length=64, required=False, label="Member (exact)")
    item_description = forms.CharField(
        max_length=200,
        required=False,
        label="Basket contains item",
        help_text="Shows all items in matching baskets.",
    )
    start_date = forms.DateField(
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        input_formats=["%Y-%m-%d"],
    )
    end_date = forms.DateField(
        required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        input_formats=["%Y-%m-%d"],
    )
    min_basket_size = forms.IntegerField(
        min_value=1, max_value=MAX_FILTER_COUNT, required=False,
        label="Minimum basket size", help_text="Distinct items per basket.",
    )
    max_basket_size = forms.IntegerField(
        min_value=1, max_value=MAX_FILTER_COUNT, required=False,
        label="Maximum basket size", help_text="Distinct items per basket.",
    )
    min_item_frequency = forms.IntegerField(
        min_value=1, max_value=MAX_FILTER_COUNT, required=False,
        label="Minimum item frequency",
        help_text="Baskets containing the same matching item after member, date and size filters.",
    )
    item_exact = forms.BooleanField(required=False, label="Match the full item name")

    def clean_item_description(self) -> str:
        """Normalise the item filter with the shared item rule."""
        value = self.cleaned_data["item_description"]
        try:
            return validate_item(value) if value else ""
        except DataValidationError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean_item_exact(self) -> bool:
        """Accept only recognised checkbox values."""
        value = str(self.data.get("item_exact", "")).lower()
        if value not in ("", "false", "true", "on", "1"):
            raise forms.ValidationError("Choose exact matching or leave the box unchecked.")
        return self.cleaned_data["item_exact"]

    def clean(self) -> dict:
        """Check the combined filters once every field is valid."""
        cleaned = super().clean()
        if not self.errors:
            try:
                self.criteria().validate()
            except DataValidationError as exc:
                raise forms.ValidationError(str(exc)) from exc
        return cleaned

    def criteria(self) -> FilterCriteria:
        """Build the filter criteria from the cleaned fields."""
        return FilterCriteria(**{name: self.cleaned_data[name] for name in FilterForm.base_fields})


class RecordForm(StrictForm):
    """Validate one record and its optimistic concurrency version."""

    member_number = forms.CharField(max_length=64, label="Member number", strip=False)
    transaction_date = forms.DateField(
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        input_formats=["%Y-%m-%d"],
    )
    item_description = forms.CharField(max_length=200, strip=False)
    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput, initial=1)

    def clean(self) -> dict:
        """Apply the shared CSV rules to each submitted field."""
        cleaned = super().clean()
        for name, validator in [
            ("member_number", validate_csv_member),
            ("item_description", validate_csv_item),
            ("transaction_date", validate_date),
        ]:
            if name in cleaned:
                try:
                    cleaned[name] = validator(cleaned[name])
                except DataValidationError as exc:
                    self.add_error(name, str(exc))
        return cleaned

    def record(self) -> BasketRecord:
        """Build the record from the cleaned fields."""
        return BasketRecord(
            self.cleaned_data["member_number"],
            self.cleaned_data["transaction_date"],
            self.cleaned_data["item_description"],
        )


class DeleteForm(StrictForm):
    """Require the last observed version when deleting a record."""

    version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


class RecommendationForm(StrictForm):
    """Select a source item and a bounded number of related items."""

    RANKINGS = (("lift", "Lift"), ("count", "Shared baskets"), ("confidence", "Confidence"))
    DEFAULT_MINIMUM = 20
    item = forms.CharField(
        max_length=200,
        required=False,
        label="Recommend from item",
        widget=forms.TextInput(attrs={"autocomplete": "off", "list": "item-choices"}),
        help_text="Type part of a name, then choose one item.",
    )
    rank_by = forms.ChoiceField(choices=RANKINGS, initial="lift", label="Rank by")
    top_k = forms.IntegerField(
        min_value=1, max_value=50, initial=5, required=False, label="Results"
    )
    min_shared_baskets = forms.IntegerField(
        min_value=1,
        max_value=200_000,
        initial=DEFAULT_MINIMUM,
        required=False,
        label="Minimum shared baskets",
    )

    def clean_item(self) -> str:
        """Look up the normalised name, including names preserved from earlier imports."""
        item = self.cleaned_data["item"]
        if not item:
            return ""
        try:
            return validate_item(item)
        except DataValidationError as exc:
            raise forms.ValidationError(str(exc)) from exc


class QueryForm(FilterForm):
    """Choose an allowlisted SQL report and its display limit."""

    query_name = forms.ChoiceField(choices=[])
    limit = forms.IntegerField(min_value=1, max_value=2000, initial=200, required=False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Load the report choices from the query catalogue."""
        super().__init__(*args, **kwargs)
        from database.queries import QUERY_CATALOG

        self.fields["query_name"].choices = list(QUERY_CATALOG.items())
