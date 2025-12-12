from .models import Loan
from django.utils import timezone

def daily_interest_cron():
    today = timezone.localdate()
    Loan.accrue_interest_for_all_loans(up_to_date=today)
