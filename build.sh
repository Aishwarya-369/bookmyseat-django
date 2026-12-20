#!/usr/bin/env bash
set -o errexit

python manage.py collectstatic --noinput
python manage.py migrate --noinput
python manage.py shell -c "from django.contrib.auth import get_user_model; User = get_user_model(); User.objects.filter(username='aishwarya').exists() or User.objects.create_superuser('aishwarya', 'aishuvijay369@gmail.com', 'Admin@12345')"
