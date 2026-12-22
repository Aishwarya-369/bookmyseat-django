# 🎬 BookMySeat — Movie Ticket Booking Platform

A full-stack cinema ticket booking web application built with **Django**, deployed on **Vercel**, and powered by a **PostgreSQL** database hosted on **Render**.

🔗 **Live Demo:** [https://bookmyseat-django.vercel.app](https://bookmyseat-django.vercel.app)

---

## ✨ Key Features

- **Movie Discovery & Filtering:** Search movies by title or cast, and filter by city, theater, genre, language, minimum rating, show timing, and release date. Includes sorting (popularity, newest, rating, price) and a dynamic match counter.
- **Recommendations:** Personalized *"Recommended for You"* section based on booking history and recently viewed movies.
- **Theater & Showtime Selection:** Browse theaters (e.g., Sathyam Cinemas, Kamala Cinemas, INOX National, PVR Palazzo IMAX) with per-seat ticket pricing.
- **Seat Booking & Payment Workflow:** Real-time seat selection, transaction recording, payment status tracking, and booking history in the user profile.
- **PDF E-Tickets:** Generate and download PDF e-tickets for confirmed bookings directly from the profile page.
- **Movie Details & Trailers:** Detailed movie pages with posters, cast/genre info, ratings, trailers, and reviews.

---

## 🛠️ Tech Stack

- **Backend:** Django (Python)
- **Frontend:** HTML, CSS, JavaScript (Django Templates)
- **Database:** PostgreSQL (hosted on Render)
- **Deployment:** Vercel (Serverless Python)
- **Media Storage:** Configured via Django `urls.py` static/media serving

---

## 🚀 Local Setup

1. Clone the repository:
   ```bash
   git clone [https://github.com/Aishwarya-369/bookmyseat-django.git](https://github.com/Aishwarya-369/bookmyseat-django.git)
   cd bookmyseat-django
