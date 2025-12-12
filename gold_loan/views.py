from decimal import Decimal
from django.utils import timezone
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction, models
from django.db.models import Q, OuterRef, Exists, Count
from django.db.models.functions import Lower, Trim
from django.shortcuts import get_object_or_404, redirect, render
from django.http import JsonResponse
from django.urls import reverse
from django.db.models import Sum
from .forms import LoanGoldItemForm, LoanForm,LoanDocument, OTPPhoneForm
from django.shortcuts import render
from django.http import JsonResponse
from .models import GoldRate,LoanAmountLog


from .forms import (
    CustomerForm,
    LoanForm,
    GoldItemFormSet,
    DocumentFormSet,
    OTPPhoneForm,
)
from .models import (
    AppAccess,
    Customer,
    Loan,
    LoanGoldItem,
    LoanGoldItemImage,
    LoanPayment,
    Notification,
    quantize_money,
    OTPRequest,
    LoanClosure,
    LoanClosureDocument,
)

SESSION_LOAN_CUSTOMER = "loan_wizard_customer_id"
SESSION_LOAN_ID = "loan_wizard_loan_id"
SESSION_LOAN_OTP = "loan_wizard_otp_id"
SESSION_LOAN_PHONE = "loan_wizard_phone"


def _ensure_access(user):
    if user.is_superuser:
        return True
    return AppAccess.objects.filter(user=user, app_label=AppAccess.GOLD_LOAN_APP).exists()


def _require_access(request):
    if not _ensure_access(request.user):
        raise PermissionDenied("You do not have access to the gold loan module.")


def _safe_invoke(obj, method_name, *args, **kwargs):
    try:
        attr = getattr(obj, method_name, None)
        if callable(attr):
            return attr(*args, **kwargs)
        else:
            return attr
    except Exception:
        return None

@login_required
def dashboard(request):
    _require_access(request)
    
    generate_overdue_notifications()

    # Fetch Active & Draft Loans
    all_loans = Loan.objects.filter(status__in=[Loan.STATUS_ACTIVE, Loan.STATUS_DRAFT])

    # FILTER OUT loans whose remaining due is 0
    loans = [loan for loan in all_loans if loan.remaining_due > 0]

    total_loans = len(loans)
    active_loans = len([l for l in loans if l.status == Loan.STATUS_ACTIVE])

    pending_amount_total = sum([loan.remaining_due for loan in loans])

    total_amount = sum([loan.total_loan_amount for loan in loans])

    customers_count = Customer.objects.count()

    today = timezone.localdate()
    today_collections = (
        LoanPayment.objects.filter(payment_date=today)
        .aggregate(total=Sum("amount"))["total"] or 0
    )

    context = {
        "loans": loans,  # filtered list
        "total_loans": total_loans,
        "total_amount": total_amount,
        "customers_count": customers_count,
        "today_collections": today_collections,
        "pending_amount_total": pending_amount_total,
        "active_loans": active_loans,
    }

    return render(request, "gold_loan/dashboard.html", context)



@login_required
def search_customers(request):
    query = request.GET.get("q", "").strip()

    if not query:
        return JsonResponse({"results": []})

    customers_qs = Customer.objects.filter(
        Q(name__icontains=query) |
        Q(mobile_number__icontains=query) |
        Q(aadhaar_number__icontains=query)
    ).order_by("name")[:10]

    results = []
    for c in customers_qs:
        results.append({
            "id": c.id,
            "name": c.name,
            "mobile_number": c.mobile_number,
            "url": reverse('gold_loan:customer_loans', args=[c.id])
        })

    return JsonResponse({"results": results})

###############################################
# NEW CUSTOMER – LOAN ENTRY (FINAL FIXED CODE)
###############################################
@login_required
def loan_entry_step1(request):
    _require_access(request)

    if request.method == "GET":
        customer_param = request.GET.get("customer_id")

        if customer_param:
            try:
                cid = int(customer_param)
                get_object_or_404(Customer, pk=cid)
                request.session[SESSION_LOAN_CUSTOMER] = cid
                request.session.modified = True
                return redirect("gold_loan:loan_entry_step2")
            except Exception:
                pass

        # clear session for fresh loan
        request.session.pop(SESSION_LOAN_ID, None)
        request.session.pop(SESSION_LOAN_CUSTOMER, None)
        request.session.pop(SESSION_LOAN_OTP, None)
        request.session.pop(SESSION_LOAN_PHONE, None)

    form = CustomerForm(request.POST or None, request.FILES or None, prefix="customer")

    if request.method == "POST" and form.is_valid():
        customer = form.save()

        request.session[SESSION_LOAN_CUSTOMER] = customer.id
        request.session[SESSION_LOAN_PHONE] = customer.mobile_number
        request.session.modified = True

        return redirect("gold_loan:loan_entry_step2")

    return render(request, "new_customer/loan_entry_step1.html", {
        "customer_form": form
    })


####################################################
# STEP 2 — PRODUCT ENTRY
####################################################
@login_required
def loan_entry_step2(request):
    _require_access(request)

    customer_id = request.session.get(SESSION_LOAN_CUSTOMER)
    if not customer_id:
        messages.error(request, "Please complete customer details first.")
        return redirect("gold_loan:loan_entry_step1")

    customer = get_object_or_404(Customer, pk=customer_id)

    loan_id = request.session.get(SESSION_LOAN_ID)
    if loan_id:
        loan = get_object_or_404(Loan, pk=loan_id)
    else:
        loan = Loan.objects.create(
            customer=customer,
            created_by=request.user,
            lot_no="TEMP",
            approved_net_grams=0,
            price_per_gram=0,
            interest_rate=0,
            total_loan_amount=0,
        )
        request.session[SESSION_LOAN_ID] = loan.id

    total_grams = loan.gold_items.aggregate(total=models.Sum("grams"))["total"] or 0

    if request.method == "POST":
        action = request.POST.get("action")
        gold_item_form = LoanGoldItemForm(request.POST, request.FILES)

        # ADD MORE ITEMS
        if action in ["add_more", "save"]:
            if gold_item_form.is_valid():
                item = gold_item_form.save(commit=False)
                item.loan = loan
                item.save()

                # Save images
                for key in ["image_1", "image_2", "image_3", "image_4"]:
                    if gold_item_form.cleaned_data.get(key):
                        LoanGoldItemImage.objects.create(
                            gold_item=item,
                            image=gold_item_form.cleaned_data[key]
                        )

                # messages.success(request, "Item added successfully.")
                return redirect("gold_loan:loan_entry_step2")

            messages.error(request, "Please correct product details.")

        # PROCEED
        if action == "proceed_next":
            if loan.gold_items.count() == 0:
                messages.error(request, "Add at least one gold item before continuing.")
                return redirect("gold_loan:loan_entry_step2")

            return redirect("gold_loan:loan_entry_sub_step2")

    else:
        gold_item_form = LoanGoldItemForm()

    return render(request, "new_customer/loan_entry_step2.html", {
        "loan": loan,
        "gold_item_form": gold_item_form,
        "total_grams": total_grams,
    })


####################################################
# STEP 2B — LOAN DETAILS + AMOUNT LOG
####################################################
@login_required
def loan_entry_sub_step2(request):
    _require_access(request)

    loan_id = request.session.get(SESSION_LOAN_ID)
    if not loan_id:
        messages.error(request, "Start loan entry first.")
        return redirect("gold_loan:loan_entry_step1")

    loan = get_object_or_404(Loan, pk=loan_id)

    total_grams = loan.gold_items.aggregate(total=models.Sum("grams"))["total"] or 0
    if total_grams == 0:
        messages.error(request, "Please add at least one product first.")
        return redirect("gold_loan:loan_entry_step2")

    if request.method == "POST":
        loan_form = LoanForm(request.POST, instance=loan)

        if loan_form.is_valid():
            loan = loan_form.save()

            # HANDLE AMOUNT LOG ROWS
            logs_to_create = []
            idx = 0

            while True:
                date_key = f"amount_log_date_{idx}"
                amount_key = f"amount_log_amount_{idx}"

                if date_key not in request.POST:
                    break

                amount_value = request.POST.get(amount_key)
                if not amount_value:
                    idx += 1
                    continue

                try:
                    amount_decimal = Decimal(amount_value)
                except:
                    messages.error(request, "Invalid amount in log.")
                    return redirect("gold_loan:loan_entry_sub_step2")

                logs_to_create.append(
                    LoanAmountLog(
                        loan=loan,
                        log_date=request.POST.get(date_key) or timezone.localdate(),
                        amount=amount_decimal,
                        medium=request.POST.get(f"amount_log_medium_{idx}") or LoanPayment.MEDIUM_CASH,
                        notes=request.POST.get(f"amount_log_notes_{idx}") or "",
                    )
                )

                idx += 1

            if logs_to_create:
                LoanAmountLog.objects.bulk_create(logs_to_create)

            # messages.success(request, "Loan details saved.")
            return redirect("gold_loan:loan_entry_step3")

        messages.error(request, "Please fix errors below.")

    else:
        loan_form = LoanForm(instance=loan)

    return render(request, "new_customer/loan_entry_sub_step_2.html", {
        "loan": loan,
        "loan_form": loan_form,
        "total_grams": total_grams,
    })


####################################################
# STEP 3 — DOCUMENT UPLOAD
####################################################
@login_required
def loan_entry_step3(request):
    _require_access(request)

    loan_id = request.session.get(SESSION_LOAN_ID)
    if not loan_id:
        messages.info(request, "Complete loan details first.")
        return redirect("gold_loan:loan_entry_step2")

    loan = get_object_or_404(Loan, pk=loan_id)

    formset = DocumentFormSet(request.POST or None, request.FILES or None, prefix="documents")

    if request.method == "POST":
        if formset.is_valid():

            for form in formset:
                if form.cleaned_data and not form.cleaned_data.get("DELETE"):
                    doc = form.save(commit=False)
                    doc.loan = loan
                    doc.save()

            # messages.success(request, "Documents added.")
            return redirect("gold_loan:loan_entry_step4")

        messages.error(request, "Fix errors in document form.")

    return render(request, "new_customer/loan_entry_step3.html", {
        "document_formset": formset,
        "loan": loan,
    })


####################################################
# STEP 4 — OTP VERIFICATION
####################################################
@login_required
def loan_entry_step4(request):
    _require_access(request)

    loan_id = request.session.get(SESSION_LOAN_ID)
    if not loan_id:
        messages.error(request, "Start loan entry first.")
        return redirect("gold_loan:loan_entry_step1")

    loan = get_object_or_404(Loan, pk=loan_id)

    if request.method == "POST":

        # CLEAN SESSION
        request.session.pop(SESSION_LOAN_ID, None)
        request.session.pop(SESSION_LOAN_PHONE, None)

        Notification.objects.create(
            customer=loan.customer,
            loan=loan,
            type=Notification.TYPE_NEW_LOAN,
            message=f"New loan added for {loan.customer.name}. Loan No: {loan.loan_number}"
        )

        messages.success(request, "Loan created successfully.")
        return redirect("gold_loan:loan_detail", loan_id=loan.id)

    phone_initial = request.session.get(SESSION_LOAN_PHONE)

    return render(request, "new_customer/loan_entry_step4.html", {
        "loan": loan,
        "loan_id": loan.id,
        "phone_initial": phone_initial,
        "phone_form": OTPPhoneForm(initial={"phone_number": phone_initial}),
    })


####################################################
# DELETE GOLD ITEM
####################################################
@login_required
def delete_gold_item(request, item_id):
    _require_access(request)

    item = get_object_or_404(LoanGoldItem, pk=item_id)
    loan = item.loan

    for img in item.images.all():
        img.delete()
    item.delete()

    messages.success(request, "Gold item deleted.")

    return redirect("gold_loan:loan_entry_step2")


@login_required
def loan_detail(request, loan_id):
    _require_access(request)
    loan = get_object_or_404(Loan, pk=loan_id)
    payments = loan.payments.all()

    interest_due = _safe_invoke(loan, "interest_due", timezone.localdate())
    if interest_due is None:
        interest_due = _safe_invoke(loan, "interest_due") or Decimal("0.00")

    interest_paid = _safe_invoke(loan, "total_interest_paid", timezone.localdate())
    if interest_paid is None:
        interest_paid = _safe_invoke(loan, "total_interest_paid") or Decimal("0.00")

    interest_pending = _safe_invoke(loan, "interest_pending", timezone.localdate())
    if interest_pending is None:
        interest_pending = _safe_invoke(loan, "interest_pending") or Decimal("0.00")

    principal_remaining = _safe_invoke(loan, "principal_remaining", timezone.localdate())
    if principal_remaining is None:
        principal_remaining = _safe_invoke(loan, "principal_remaining") or None

    
    documents = loan.documents.all()   # OR loan.loandocument_set.all()

    return render(request, "gold_loan/loan_detail.html", {
        "loan": loan,
        "payments": payments,
        "documents": documents,    
        "interest_due": interest_due,
        "interest_paid": interest_paid,
        "interest_pending": interest_pending,
        "principal_remaining": principal_remaining,
        "remaining_due": loan.remaining_due,
    })





from django.db.models import Sum
from decimal import Decimal

@login_required
def loan_payment(request, loan_id):
    loan = get_object_or_404(Loan.objects.select_related('customer'), id=loan_id)
    today = timezone.localdate()

   
    if loan.last_interest_calculated_date is None:
        loan.last_interest_calculated_date = loan.created_at.date()
        loan.save(update_fields=["last_interest_calculated_date"])

    # Accrue interest including today's interest
    loan.accrue_interest_up_to(today + timezone.timedelta(days=1))
    loan.refresh_from_db()

    
    payments_agg = LoanPayment.objects.filter(loan=loan).aggregate(
        principal_sum=Sum('principal_component'),
        interest_sum=Sum('interest_component'),
        total_sum=Sum('amount')
    )
    principal_paid = payments_agg.get('principal_sum') or Decimal("0.00")
    interest_paid = payments_agg.get('interest_sum') or Decimal("0.00")
    total_paid = payments_agg.get('total_sum') or Decimal("0.00")
    pending_interest = loan.pending_interest
    original_principal = loan.total_loan_amount or Decimal("0.00") 
    principal_remaining = loan.principal_remaining()
    total_interest_accrued = loan.total_interest_accrued or Decimal("0.00")
    daily_interest = quantize_money(loan.daily_interest_amount())
    closing_amount = quantize_money(principal_remaining + pending_interest)
    pending_amount = quantize_money(max(closing_amount - total_paid, Decimal("0.00")))

    
    if request.method == "POST":
        payment_amount_raw = request.POST.get("payment_amount")
        medium = request.POST.get("medium", LoanPayment.MEDIUM_CASH)
        notes = request.POST.get("notes", "")

        try:
            payment_amount = quantize_money(Decimal(payment_amount_raw or "0"))
        except:
            messages.error(request, "Invalid payment amount.")
            return redirect("gold_loan:loan_payment", loan_id=loan.id)

        if payment_amount <= 0:
            messages.error(request, "Payment must be positive.")
            return redirect("gold_loan:loan_payment", loan_id=loan.id)

        with transaction.atomic():

            breakdown = loan.apply_payment(payment_amount, payment_date=today)

            LoanPayment.objects.create(
                loan=loan,
                payment_date=today,
                amount=payment_amount,
                medium=medium,
                notes=notes,
                interest_component=breakdown.get('interest_deducted', Decimal("0")),
                principal_component=breakdown.get('principal_deducted', Decimal("0")),
            )

            loan.refresh_from_db()

            # 🔥 AUTO-CLOSE REDIRECT
            if loan.status == Loan.STATUS_CLOSED:
                messages.success(request, "Loan fully paid and CLOSED successfully.")
                return redirect("gold_loan:closed_loans")

            Notification.objects.create(
                customer=loan.customer,
                loan=loan,
                type=Notification.TYPE_PAYMENT,
                message=f"PAYMENT_SUCCESS::Payment of ₹{payment_amount} received from {loan.customer.name}."
            )

            messages.success(request, f"PAYMENT_SUCCESS::Payment ₹{payment_amount} recorded successfully.")

        return redirect("gold_loan:loan_detail", loan_id=loan.id)


    
    context = {
        "loan": loan,
        "original_principal": quantize_money(original_principal),
        "remaining_principal": quantize_money(principal_remaining),
        "pending_interest": quantize_money(pending_interest),
        "daily_interest": daily_interest,
        "closing_amount": closing_amount,
        "total_paid": quantize_money(total_paid),
        "pending_amount": pending_amount,
        "total_interest_accrued": quantize_money(total_interest_accrued),
        "total_interest_paid": quantize_money(interest_paid),
        "total_principal_paid": quantize_money(principal_paid),
        "interest_rate": loan.interest_rate,
    }

    return render(request, "gold_loan/loan_payment.html", context)



@login_required
def loan_edit(request, loan_id):
    _require_access(request)
    loan = get_object_or_404(Loan, pk=loan_id)

    loan_form = LoanForm(request.POST or None, instance=loan)

    submitted_keys = set(request.POST.keys())
    formset_submitted = any(k.endswith('-TOTAL_FORMS') for k in submitted_keys)

    gold_item_formset = None
    if request.method == "POST" and formset_submitted:
        gold_item_formset = GoldItemFormSet(request.POST, request.FILES)
    else:
        initial_items = [
            {
                "item_name": it.item_name,
                "carat_value": it.carat_value,
                "grams": it.grams,
                "description": it.description,
            }
            for it in loan.gold_items.all()
        ]
        gold_item_formset = GoldItemFormSet(initial=initial_items)

    if request.method == "POST":
        if loan_form.is_valid():
            with transaction.atomic():
                loan = loan_form.save(commit=False)
                loan.save()

                if formset_submitted:
                    if gold_item_formset.is_valid():
                        loan.gold_items.all().delete()
                        total_grams = Decimal("0.00")
                        for f in gold_item_formset:
                            if getattr(f, "cleaned_data", None) and not f.cleaned_data.get("DELETE", False):
                                item = LoanGoldItem.objects.create(
                                    loan=loan,
                                    item_name=f.cleaned_data["item_name"],
                                    carat_value=f.cleaned_data["carat_value"],
                                    grams=f.cleaned_data["grams"],
                                    description=f.cleaned_data.get("description", ""),
                                )
                                for img_field in ("image_1", "image_2", "image_3", "image_4"):
                                    img = f.cleaned_data.get(img_field)
                                    if img:
                                        LoanGoldItemImage.objects.create(gold_item=item, image=img)
                                total_grams += item.grams or Decimal("0.00")
                        loan.total_actual_grams = total_grams
                        loan.save()
                    else:
                        messages.error(request, "Please fix the errors in items below.")
                        for i, f in enumerate(gold_item_formset.forms):
                            if f.errors:
                                messages.error(request, f"Item #{i+1} errors: {f.errors}")
                        return render(
                            request,
                            "gold_loan/loan_edit.html",
                            {"form": loan_form, "loan": loan, "gold_item_formset": gold_item_formset},
                        )

                messages.success(request, f"Payment ₹{payment_amount} recorded successfully.")
                return redirect("gold_loan:loan_detail", loan_id=loan.id)

        else:
            messages.error(request, "Please fix the errors in the loan form.")
            return render(
                request,
                "gold_loan/loan_edit.html",
                {"form": loan_form, "loan": loan, "gold_item_formset": gold_item_formset},
            )

    return render(
        request,
        "gold_loan/loan_edit.html",
        {"form": loan_form, "loan": loan, "gold_item_formset": gold_item_formset},
    )


# @login_required
# def loan_close(request, loan_id):
#     _require_access(request)

#     loan = get_object_or_404(Loan, id=loan_id)
#     if request.method == 'POST':
#         if hasattr(loan, 'accrue_interest_up_to'):
#             try:
#                 loan.accrue_interest_up_to(timezone.localdate())
#             except Exception:
#                 pass

#         pending_interest = None
#         if hasattr(loan, 'pending_interest'):
#             pending_interest = loan.pending_interest
#         elif hasattr(loan, 'interest_pending'):
#             try:
#                 pending_interest = loan.interest_pending(timezone.localdate())
#             except TypeError:
#                 try:
#                     pending_interest = loan.interest_pending()
#                 except Exception:
#                     pending_interest = None
#             except Exception:
#                 pending_interest = None

#         if pending_interest is None:
#             pending_interest = Decimal('0.00')

#         try:
#             total_due = (loan.total_loan_amount + pending_interest).quantize(Decimal('0.01'))
#         except Exception:
#             try:
#                 total_due = (Decimal(loan.total_loan_amount) + Decimal(pending_interest)).quantize(Decimal('0.01'))
#             except Exception:
#                 total_due = Decimal('1.00')

#         if total_due <= Decimal('0.00'):
#             loan.status = Loan.STATUS_CLOSED
#             loan.save(update_fields=['status', 'updated_at'])
#             return redirect('gold_loan:loan_detail', loan_id=loan.id)
#         else:
#             return redirect('gold_loan:loan_payment', loan_id=loan.id)

#     context = {
#         'loan': loan,
#         'principal_remaining': loan.principal_remaining() if hasattr(loan, 'principal_remaining') else None,
#         'pending_interest': getattr(loan, 'pending_interest', None),
#     }
#     return render(request, 'gold_loan/loan_close.html', context)


@login_required
def customer_loans(request, customer_id):
    _require_access(request)

    customer = get_object_or_404(Customer, pk=customer_id)
    loans = Loan.objects.filter(customer=customer).order_by('-created_at')

    return render(request, "gold_loan/customer_loans.html", {
        "customer": customer,
        "customer_id": customer_id,   
        "loans": loans,
    })
    
    
def home(request):
    # Show Active + Draft loans (same as dashboard)
    loans = Loan.objects.filter(status__in=[Loan.STATUS_ACTIVE, Loan.STATUS_DRAFT])

    pending_amount_total = sum([loan.remaining_due for loan in loans])

    context = {
        "total_loans": loans.count(),
        "customers_count": Customer.objects.count(),
        "today_collections": LoanPayment.objects.filter(
            payment_date=timezone.localdate()
        ).aggregate(total=Sum("amount"))["total"] or 0,

        # Show recently created active or draft loans
        "recent_loans": Loan.objects.filter(
            status__in=[Loan.STATUS_ACTIVE, Loan.STATUS_DRAFT]
        ).order_by("-created_at")[:7],

        "pending_amount_total": pending_amount_total,
        "active_loans": loans.filter(status=Loan.STATUS_ACTIVE).count(),
    }

    return render(request, "gold_loan/home.html", context)



def customers(request):
    sort_option = request.GET.get("sort")
    if sort_option:
        request.session["customer_sort"] = sort_option
        return redirect("gold_loan:customers")

    sort_by = request.session.get("customer_sort", "name")

    qs = Customer.objects.annotate(
        total_loans=Count("loans"),
        has_pending=Exists(
            Loan.objects.filter(customer=OuterRef("pk"), status="Pending")
        )
    )

    # sorting
    if sort_by == "name":
        qs = qs.order_by(Lower(Trim("name")))
    elif sort_by == "date":
        qs = qs.order_by("-id")
    elif sort_by == "pending":
        qs = qs.order_by("-has_pending", Lower(Trim("name")))

    # Convert queryset → list with index for true horizontal ordering
    customers = list(qs)

    for idx, c in enumerate(customers):
        c.order_index = idx  # dynamic attribute

    return render(request, "gold_loan/customers.html", {
        "customers": customers,
        "active_sort": sort_by,
    })


def calculate_gold_value(request):
    """AJAX API to calculate eligible amount"""
    grams = float(request.GET.get("grams", 0))
    carat = int(request.GET.get("carat", 22))

    try:
        rate = GoldRate.objects.get(carat=carat).rate_per_gram
    except GoldRate.DoesNotExist:
        return JsonResponse({"amount": 0})

    eligible_amount = grams * rate  

    return JsonResponse({"amount": eligible_amount})



#NOTIFICATION 

@login_required
def notifications(request):
    notes = Notification.objects.order_by("-created_at")
    return render(request, "gold_loan/notifications.html", {"notifications": notes})


@login_required
def notifications_list(request):
    notifications = Notification.objects.select_related("customer", "loan")\
                        .order_by("-created_at")

    return render(request, "gold_loan/notifications.html", {
        "notifications": notifications
    })


def generate_overdue_notifications():
    today = timezone.localdate()
    loans = Loan.objects.filter(status=Loan.STATUS_ACTIVE)

    for loan in loans:
        last_payment = loan.payments.order_by('-payment_date').first()

        if not last_payment:
            continue  # skip loans with no payments at all

        days_since = (today - last_payment.payment_date).days

        if days_since >= 28:
            Notification.objects.get_or_create(
                customer=loan.customer,
                loan=loan,
                type=Notification.TYPE_OVERDUE,
                message=f"{loan.customer.name} has not made a payment in {days_since} days."
            )

@login_required
def add_loan_step1(request, customer_id):
    _require_access(request)

    customer = get_object_or_404(Customer, pk=customer_id)

    # Save customer + phone in session
    request.session[SESSION_LOAN_CUSTOMER] = customer.id
    request.session[SESSION_LOAN_PHONE] = customer.mobile_number
    request.session.modified = True

    # Fetch or create draft loan
    loan_id = request.session.get(SESSION_LOAN_ID)
    loan = Loan.objects.filter(pk=loan_id, customer=customer).first() if loan_id else None

    if not loan:
        loan = Loan.objects.create(
            customer=customer,
            created_by=request.user,
            lot_no="TEMP",
            approved_net_grams=0,
            price_per_gram=0,
            interest_rate=0,
            total_loan_amount=0,
        )
        request.session[SESSION_LOAN_ID] = loan.id

    # total grams
    total_grams = loan.gold_items.aggregate(total=models.Sum("grams"))["total"] or 0

    if request.method == "POST":
        action = request.POST.get("action")
        gold_item_form = LoanGoldItemForm(request.POST, request.FILES)

        # ADD ITEM
        if action in ["add_more", "save"]:
            if gold_item_form.is_valid():
                item = gold_item_form.save(commit=False)
                item.loan = loan
                item.save()

                # Save images
                for key in ["image_1", "image_2", "image_3", "image_4"]:
                    img = gold_item_form.cleaned_data.get(key)
                    if img:
                        LoanGoldItemImage.objects.create(gold_item=item, image=img)

                # messages.success(request, "Item added successfully.")
                return redirect("gold_loan:add_loan_step1", customer_id=customer.id)

            else:
                messages.error(request, "Please correct product details.")

        # PROCEED TO LOAN DETAILS
        if action == "proceed_next":
            if loan.gold_items.count() == 0:
                messages.error(request, "Please add at least one product before continuing.")
                return redirect("gold_loan:add_loan_step1", customer_id=customer.id)

            return redirect("gold_loan:add_loan_step2", customer_id=customer.id)

    else:
        gold_item_form = LoanGoldItemForm()

    return render(request, "existing_customer_loan/add_loan_step1.html", {
    "loan": loan,
    "gold_item_form": gold_item_form,
    "total_grams": total_grams,
    "customer": customer,
    "is_existing_customer": True,
})


@login_required
def add_loan_step2(request, customer_id):
    _require_access(request)

    customer = get_object_or_404(Customer, pk=customer_id)
    loan_id = request.session.get(SESSION_LOAN_ID)

    if not loan_id:
        messages.error(request, "Start loan entry first.")
        return redirect("gold_loan:add_loan_step1", customer_id=customer.id)

    loan = get_object_or_404(Loan, pk=loan_id)
    total_grams = loan.gold_items.aggregate(total=models.Sum("grams"))["total"] or 0

    if total_grams == 0:
        messages.error(request, "Please add at least one product before loan details.")
        return redirect("gold_loan:add_loan_step1", customer_id=customer.id)

    if request.method == "POST":
        loan_form = LoanForm(request.POST, instance=loan)
        if loan_form.is_valid():
            loan_form.save()
            messages.success(request, "Loan details saved.")
            return redirect("gold_loan:add_loan_step3", customer_id=customer.id)
        else:
            messages.error(request, "Please fill all required loan fields.")
    else:
        loan_form = LoanForm(instance=loan, initial={"approved_net_grams": total_grams})

    return render(request, "existing_customer_loan/add_loan_step2.html", {
        "loan": loan,
        "loan_form": loan_form,
        "total_grams": total_grams,
        "customer": customer,
        "is_existing_customer": True,
    })


@login_required
def add_loan_step3(request, customer_id):
    _require_access(request)

    customer = get_object_or_404(Customer, pk=customer_id)
    loan_id = request.session.get(SESSION_LOAN_ID)

    if not loan_id:
        messages.error(request, "Start loan entry first.")
        return redirect("gold_loan:add_loan_step1", customer_id=customer.id)

    loan = get_object_or_404(Loan, pk=loan_id)

    document_formset = DocumentFormSet(request.POST or None, request.FILES or None, prefix="documents")

    if request.method == "POST":
        if document_formset.is_valid():

            # Save all documents
            for form in document_formset:
                if form.cleaned_data and not form.cleaned_data.get("DELETE"):
                    doc = form.save(commit=False)
                    doc.loan = loan
                    doc.save()

            return redirect("gold_loan:add_loan_step4", customer_id=customer.id)

        else:
            messages.error(request, "Please check document upload fields.")

    return render(request, "existing_customer_loan/add_loan_step3.html", {
        "document_formset": document_formset,
        "loan": loan,
        "customer": customer,
        "is_existing_customer": True,
    })


@login_required
def add_loan_step4(request, customer_id):
    _require_access(request)

    loan_id = request.session.get(SESSION_LOAN_ID)
    if not loan_id:
        messages.error(request, "Complete previous steps first.")
        return redirect("gold_loan:add_loan_step1", customer_id=customer_id)

    loan = get_object_or_404(Loan, pk=loan_id)

    phone_initial = request.session.get(SESSION_LOAN_PHONE) or loan.customer.mobile_number
    phone_form = OTPPhoneForm(initial={"phone_number": phone_initial})

    if request.method == "POST":

        Notification.objects.create(
            customer=loan.customer,
            loan=loan,
            type=Notification.TYPE_NEW_LOAN,
            message=f"New loan added for {loan.customer.name}. Loan No: {loan.loan_number}"
        )

        # cleanup
        request.session.pop(SESSION_LOAN_ID, None)
        request.session.pop(SESSION_LOAN_PHONE, None)

        messages.success(request, "Loan created successfully.")
        return redirect("gold_loan:loan_detail", loan_id=loan.id)

    return render(request, "existing_customer_loan/add_loan_step4.html", {
        "loan": loan,
        "loan_id": loan.id,
        "phone_form": phone_form,
        "phone_initial": phone_initial,
        "customer": loan.customer,
        "is_existing_customer": True,
    })



@login_required
def delete_loan_document(request, doc_id):
    _require_access(request)

    doc = get_object_or_404(LoanDocument, pk=doc_id)
    customer_id = doc.loan.customer.id
    loan = doc.loan

    if doc.file:
        doc.file.delete(save=False)

    doc.delete()
    messages.success(request, "Document deleted successfully.")

    return redirect("gold_loan:add_loan_step3", customer_id=customer_id)



@login_required
def closed_loans(request):
    _require_access(request)

    loans = Loan.objects.filter(status=Loan.STATUS_CLOSED).order_by("-closed_date")

    return render(request, "new/closed_loans.html", {
        "loans": loans,
        "total_closed": loans.count(),
    })


@login_required
def loan_extend(request, loan_id):
    _require_access(request)

    loan = get_object_or_404(Loan, id=loan_id)

    # Only process POST (after user confirms popup)
    if request.method == "POST":

        # 1️⃣ Close the old loan permanently
        loan.status = Loan.STATUS_CLOSED
        loan.closed_date = timezone.localdate()
        loan.save(update_fields=["status", "closed_date"])

        # 2️⃣ Create the new loan draft
        new_loan = Loan.objects.create(
            customer=loan.customer,
            created_by=request.user,
            lot_no="TEMP",
            approved_net_grams=0,
            price_per_gram=0,
            interest_rate=0,
            total_loan_amount=0,
            previous_loan=loan,   # link old → new
            status=Loan.STATUS_DRAFT,
        )

        # 3️⃣ Start the existing-customer loan creation flow
        request.session["loan_wizard_customer_id"] = loan.customer.id
        request.session["loan_wizard_loan_id"] = new_loan.id
        request.session["loan_wizard_phone"] = loan.customer.mobile_number

        messages.success(request, "Loan successfully extended. Please enter new loan details.")
        return redirect("gold_loan:add_loan_step1", customer_id=loan.customer.id)

    # If not POST, return back
    return redirect("gold_loan:loan_detail", loan_id=loan.id)


@login_required
def loan_close_start(request, loan_id):
    _require_access(request)

    loan = get_object_or_404(Loan, id=loan_id)

    # We still create OTPRequest for record (optional)
    import random
    otp = f"{random.randint(100000, 999999)}"
    otp_req = OTPRequest.objects.create(
        user=request.user,
        code=otp,
        purpose=OTPRequest.PURPOSE_LOAN_CLOSE,
        target_phone=loan.customer.mobile_number,
        expires_at=timezone.now() + timezone.timedelta(minutes=5),
        metadata={"loan_id": loan.id},
    )

    print("DEBUG OTP:", otp)  # Console OTP

    request.session["close_otp_id"] = otp_req.id

    return redirect("gold_loan:loan_close_otp", loan_id=loan_id)




@login_required
def loan_close_verify(request, loan_id):
    _require_access(request)

    otp_id = request.session.get("close_otp_id")
    otp = get_object_or_404(OTPRequest, id=otp_id)

    entered = request.POST.get("otp")

    if otp.verify(entered):
        return redirect("gold_loan:loan_close_page", loan_id=loan_id)

    messages.error(request, "Invalid OTP")
    return redirect("gold_loan:loan_close_start", loan_id=loan_id)



@login_required
def loan_close_page(request, loan_id):
    _require_access(request)
    loan = get_object_or_404(Loan, id=loan_id)

    closure, created = LoanClosure.objects.get_or_create(
        loan=loan,
        defaults={
            "closed_by": request.user,
            "otp_request_id": request.session.get("close_otp_id"),
            "confirmed": False,
        }
    )

    if request.method == "POST":
        rows = int(request.POST.get("total_rows", 0))
        action = request.POST.get("action")   # <---- IMPORTANT FIX

        closure.closure_notes = request.POST.get("notes", "")
        closure.confirmed = True
        closure.save()

        # SAVE DOC ROWS
        for i in range(rows):
            name = request.POST.get(f"doc_name_{i}")
            file = request.FILES.get(f"doc_file_{i}")
            if name and file:
                LoanClosureDocument.objects.create(
                    closure=closure,
                    document_type=name,
                    file=file
                )

        # NORMAL CLOSE → PAYMENT PAGE
        if action == "close":
            return redirect("gold_loan:loan_close_payment", loan_id=loan.id)

        # CLOSE & EXTEND → EXTENSION PAYMENT PAGE
        if action == "close_extend":
            return redirect("gold_loan:loan_extend_payment", loan_id=loan.id)

        return redirect("gold_loan:loan_detail", loan_id=loan.id)

    return render(request, "loan_close/closure_page.html", {
        "loan": loan,
        "closure": closure,
        "created": created,
    })




@login_required
def loan_close_otp(request, loan_id):
    _require_access(request)

    loan = get_object_or_404(Loan, id=loan_id)

    # If POST -> always pass (because frontend handled OTP)
    if request.method == "POST":
        return redirect("gold_loan:loan_close_page", loan_id=loan.id)

    return render(request, "gold_loan/loan_close_otp.html", {"loan": loan})



@login_required
def loan_close_payment(request, loan_id):
    _require_access(request)

    loan = get_object_or_404(Loan, id=loan_id)

    action = request.GET.get("action", "close")   # <<< NEW

    # Correct closing amount calculation
    principal_remaining = loan.principal_remaining()
    interest_pending = loan.pending_interest
    closing_amount = principal_remaining + interest_pending

    if request.method == "POST":
        amount = Decimal(request.POST.get("payment_amount") or "0")
        medium = request.POST.get("medium", LoanPayment.MEDIUM_CASH)

        if amount <= 0:
            messages.error(request, "Enter valid amount")
            return redirect("gold_loan:loan_close_payment", loan_id=loan.id)

        with transaction.atomic():

            breakdown = loan.apply_payment(amount)

            LoanPayment.objects.create(
                loan=loan,
                amount=amount,
                payment_date=timezone.localdate(),
                medium=medium,
                interest_component=breakdown["interest_deducted"],
                principal_component=breakdown["principal_deducted"],
            )

            loan.refresh_from_db()

            # Fully paid
            if loan.is_fully_closed():
                loan.close_loan()

                # EXTEND WORKFLOW
                if action == "close_extend":
                    new_loan = Loan.objects.create(
                        customer=loan.customer,
                        created_by=request.user,
                        lot_no="TEMP",
                        approved_net_grams=0,
                        price_per_gram=0,
                        interest_rate=0,
                        total_loan_amount=0,
                        previous_loan=loan,
                        status=Loan.STATUS_DRAFT,
                    )

                    request.session["loan_wizard_customer_id"] = loan.customer.id
                    request.session["loan_wizard_loan_id"] = new_loan.id
                    request.session["loan_wizard_phone"] = loan.customer.mobile_number

                    messages.success(request, "Loan closed & ready for extension.")
                    return redirect("gold_loan:add_loan_step1", customer_id=loan.customer.id)

                # SIMPLE CLOSE
                messages.success(request, "Loan fully closed successfully.")
                return redirect("gold_loan:closed_loans")

        return redirect("gold_loan:loan_detail", loan_id=loan.id)

    return render(request, "gold_loan/close_payment.html", {
        "loan": loan,
        "principal_remaining": principal_remaining,
        "interest_pending": interest_pending,
        "closing_amount": closing_amount,
    })




@login_required
def loan_extend_payment(request, loan_id):
    _require_access(request)

    loan = get_object_or_404(Loan, id=loan_id)

    principal = loan.total_loan_amount
    interest_pending = loan.pending_interest
    closing_amount = principal + interest_pending

    if request.method == "POST":
        amount = Decimal(request.POST.get("payment_amount") or "0")
        medium = request.POST.get("medium", LoanPayment.MEDIUM_CASH)

        if amount <= 0:
            messages.error(request, "Enter valid payment amount")
            return redirect("gold_loan:loan_extend_payment", loan_id=loan.id)

        with transaction.atomic():
            breakdown = loan.apply_payment(amount)

            LoanPayment.objects.create(
                loan=loan,
                amount=amount,
                payment_date=timezone.localdate(),
                medium=medium,
                interest_component=breakdown["interest_deducted"],
                principal_component=breakdown["principal_deducted"],
            )

            loan.refresh_from_db()

            # Fully paid → close the old loan and extend
            if loan.is_fully_closed():
                loan.close_loan()

                # Create new loan draft
                new_loan = Loan.objects.create(
                    customer=loan.customer,
                    created_by=request.user,
                    lot_no="TEMP",
                    status=Loan.STATUS_DRAFT,
                    previous_loan=loan,
                    approved_net_grams=0,
                    price_per_gram=0,
                    interest_rate=0,
                    total_loan_amount=0,
                )

                # Store in session
                request.session["loan_wizard_customer_id"] = loan.customer.id
                request.session["loan_wizard_loan_id"] = new_loan.id
                request.session["loan_wizard_phone"] = loan.customer.mobile_number

                messages.success(request, "Loan closed & extended. Continue entering new loan details.")
                return redirect("gold_loan:add_loan_step1", customer_id=loan.customer.id)

        messages.warning(request, "Payment recorded but some amount is still pending.")
        return redirect("gold_loan:loan_detail", loan_id=loan.id)

    return render(request, "gold_loan/extend_payment.html", {
        "loan": loan,
        "principal_remaining": principal,
        "interest_pending": interest_pending,
        "closing_amount": closing_amount,
    })
