from django.db import models
from django.contrib.auth.models import AbstractUser

class CustomUser(AbstractUser):
    # The theme this person chose for the backstage pages (a daisyUI theme name, see backstage/themes.py); blank: automatic.
    theme = models.CharField(max_length=40, blank=True)
