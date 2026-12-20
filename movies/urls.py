from django.urls import path
from . import views

urlpatterns = [
    path('', views.movie_list, name='movie_list'),
    path('<int:movie_id>/theaters/', views.theater_list, name='theater_list'),
    path('theater/<int:theater_id>/seats/book/', views.book_seats, name='book_seats'),
    path('checkout/<int:payment_id>/', views.checkout_payment, name='checkout_payment'),
    path('payment/verify/<int:payment_id>/', views.verify_payment, name='verify_payment'),
    path('payment/fail/<int:payment_id>/', views.fail_payment, name='fail_payment'),
    path('payment/retry/<int:payment_id>/', views.retry_payment, name='retry_payment'),
    path('payment/cancel/<int:payment_id>/', views.cancel_payment, name='cancel_payment'),
    path('webhook/razorpay/', views.razorpay_webhook, name='razorpay_webhook'),
    path('ticket/<int:booking_id>/pdf/', views.download_ticket_pdf, name='download_ticket_pdf'),
    path('admin-dashboard/', views.admin_dashboard, name='admin_dashboard'),
    path('admin-dashboard/export-csv/', views.export_admin_csv, name='export_admin_csv'),
]