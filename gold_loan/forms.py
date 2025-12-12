
from django import forms
from django.forms import BaseFormSet, formset_factory
from decimal import Decimal

from .models import (
    Customer,
    Loan,
    LoanDocument,
    LoanGoldItem,
    LoanGoldItemImage,
)

DOCUMENT_TYPES = [
    ("aadhaar", "Aadhaar Card"),
    ("pan", "PAN Card"),
    ("voter", "Voter ID"),
    ("license", "Driving License"),
    ("passport", "Passport"),
    ("__other__", "Other Document"),
]



class RequiredFormSet(BaseFormSet):
    """
    Ensures at least ONE form is filled inside formsets like
    Gold Items and Loan Documents.
    """
    def clean(self):
        super().clean()
        if any(self.errors):
            return

        valid_forms = [
            f for f in self.forms
            if getattr(f, "cleaned_data", None) and not f.cleaned_data.get("DELETE")
        ]

        if not valid_forms:
            raise forms.ValidationError("Please add at least one entry.")



class CustomerForm(forms.ModelForm):
    class Meta:
        model = Customer
        fields = [
            "name",
            "alternate_name",
            "mobile_number",
            "alternate_number",
            "email",
            "address",
            "aadhaar_number",
            "company",
            "photo",
        ]
        widgets = {
            "address": forms.Textarea(attrs={"rows": 3}),
        }



class LoanForm(forms.ModelForm):
    lot_no = forms.CharField(required=True)
    approved_net_grams = forms.DecimalField(required=True, min_value=0.01)
    price_per_gram = forms.DecimalField(required=True, min_value=0.01)
    interest_rate = forms.DecimalField(required=True, min_value=0.01)

    class Meta:
        model = Loan
        fields = [
            "lot_no",
            "approved_net_grams",
            "price_per_gram",
            "interest_rate",
            "notes",
            "pledge_bank_name",
            "pledge_bank_address",
            "pledge_receipt_no",
        ]
        widgets = {
            "lot_no": forms.TextInput(attrs={"class": "form-control", "required": "required"}),
            "approved_net_grams": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "required": "required"}),
            "price_per_gram": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "required": "required"}),
            "interest_rate": forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "required": "required"}),
            "notes": forms.Textarea(attrs={"rows": 3, "class": "form-control"}),
            "pledge_bank_name": forms.TextInput(attrs={"class": "form-control"}),
            "pledge_bank_address": forms.Textarea(attrs={"rows": 3, "class": "form-control"}),
            "pledge_receipt_no": forms.TextInput(attrs={"class": "form-control"}),
        }




    def clean_interest_rate(self):
        r = self.cleaned_data.get('interest_rate') or Decimal('0.00')
        if r < 0:
            raise forms.ValidationError("Interest rate cannot be negative")
        return r

    def clean_price_per_gram(self):
        p = self.cleaned_data.get('price_per_gram') or Decimal('0.00')
        if p < 0:
            raise forms.ValidationError("Price per gram cannot be negative")
        return p



class LoanDocumentForm(forms.ModelForm):
    OTHER_OPTION = "__other__"

    document_type = forms.ChoiceField(
        choices=[
            ("aadhaar", "Aadhaar"),
            ("pan", "PAN"),
            ("driving", "Driving Licence"),
            ("voter", "Voter ID"),
            (OTHER_OPTION, "Other"),
        ],
        widget=forms.Select(attrs={"class": "doc-type-select"}),
    )

    other_document_name = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Enter document name"}),
    )

    class Meta:
        model = LoanDocument
        fields = ["document_type", "other_document_name", "file"]

    def clean(self):
        cleaned = super().clean()
        doc_type = cleaned.get("document_type")
        other_doc = cleaned.get("other_document_name")

        # If "Other", require user to type document name
        if doc_type == self.OTHER_OPTION:
            if not other_doc:
                self.add_error("other_document_name", "Please enter document name.")
            cleaned["document_type"] = other_doc  # store custom name into field

        return cleaned



class LoanGoldItemForm(forms.ModelForm):

    item_name = forms.CharField(required=False, widget=forms.TextInput(attrs={
        "class": "form-control",
        "required": False
    }))

    carat_value = forms.ChoiceField(
        required=False,
        choices=LoanGoldItem.CARAT_CHOICES,
        widget=forms.Select(attrs={
            "class": "form-control",
            "required": False
        })
    )


    grams = forms.DecimalField(required=False, widget=forms.NumberInput(attrs={
        "class": "form-control",
        "step": "0.01",
        "required": False
    }))

    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control","rows":3,"required": False})
    )


    image_1 = forms.ImageField(required=False, widget=forms.ClearableFileInput(attrs={"required": False}))
    image_2 = forms.ImageField(required=False, widget=forms.ClearableFileInput(attrs={"required": False}))
    image_3 = forms.ImageField(required=False, widget=forms.ClearableFileInput(attrs={"required": False}))
    image_4 = forms.ImageField(required=False, widget=forms.ClearableFileInput(attrs={"required": False}))

    class Meta:
        model = LoanGoldItem
        fields = ["item_name", "carat_value", "grams", "description"]

    def clean(self):
        cleaned = super().clean()

        action = self.data.get("action")

        
        if action == "continue":
            return cleaned

      
        item_name = cleaned.get("item_name")
        carat_value = cleaned.get("carat_value")
        grams = cleaned.get("grams")

        if not item_name or not carat_value or not grams:
            raise forms.ValidationError("Please fill in item name, carat value, and grams.")

        # image validation
        images = [
            cleaned.get("image_1"),
            cleaned.get("image_2"),
            cleaned.get("image_3"),
            cleaned.get("image_4"),
        ]

        uploaded_count = sum(1 for img in images if img)

        if uploaded_count < 2:
            raise forms.ValidationError("Please upload at least 2 images.")

        return cleaned

class OTPPhoneForm(forms.Form):
    phone_number = forms.CharField(
        max_length=20,
        widget=forms.TextInput(attrs={"placeholder": "Enter phone number"}),
    )


class OTPVerificationForm(forms.Form):
    code = forms.CharField(
        max_length=6,
        widget=forms.TextInput(attrs={"placeholder": "Enter OTP", "autocomplete": "one-time-code"}),
    )


DocumentFormSet = formset_factory(
    LoanDocumentForm,
    formset=RequiredFormSet,
    extra=1
)

GoldItemFormSet = formset_factory(
    LoanGoldItemForm,
    formset=RequiredFormSet,
    extra=1,   # ensures at least one blank form
    max_num=1  # makes sure only 1 product entry is allowed
)
