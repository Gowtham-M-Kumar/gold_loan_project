from django.urls import path
from . import views

app_name = 'gold_loan'

urlpatterns = [
    path("", views.home, name="home"),
    path("dashboard/", views.dashboard, name="dashboard"),


    path("search/customers/", views.search_customers, name="search_customers"),
    path("customers/", views.customers, name="customers"),
    path("customers/<int:customer_id>/loans/", views.customer_loans, name="customer_loans"),

    path('loan/new/personal/', views.loan_entry_step1, name='loan_entry_step1'),
    path('loan/new/product/', views.loan_entry_step2, name='loan_entry_step2'),
    path('loan/new/loan-details/', views.loan_entry_sub_step2, name='loan_entry_sub_step2'),
    path('loan/new/documents/', views.loan_entry_step3, name='loan_entry_step3'),
    path('loan/new/otp/', views.loan_entry_step4, name='loan_entry_step4'),
    
    path("loan/item/<int:item_id>/delete/", views.delete_gold_item, name="delete_gold_item"),
    path("loan/document/<int:doc_id>/delete/", views.delete_loan_document, name="delete_loan_document"),

    path('loan/<int:loan_id>/', views.loan_detail, name='loan_detail'),
    path('loan/<int:loan_id>/payments/', views.loan_payment, name='loan_payment'),
    path('loan/<int:loan_id>/edit/', views.loan_edit, name='loan_edit'),
    path('loan/<int:loan_id>/close/', views.loan_close, name='loan_close'),
    
    path("customer/<int:customer_id>/loan/add/step1/", views.add_loan_step1, name="add_loan_step1"),
    path("customer/<int:customer_id>/loan/add/step2/", views.add_loan_step2, name="add_loan_step2"),
    path("customer/<int:customer_id>/loan/add/step3/", views.add_loan_step3, name="add_loan_step3"),
    path("customer/<int:customer_id>/loan/add/step4/", views.add_loan_step4, name="add_loan_step4"),
    
    path("notifications/", views.notifications_list, name="notifications"),
    
    path("calculate_gold_value/", views.calculate_gold_value, name="calculate_gold_value"),
    
    path("closed-loans/", views.closed_loans, name="closed_loans"),
    
    
    path("loan/<int:loan_id>/extend/", views.loan_extend, name="loan_extend"),
    




]
