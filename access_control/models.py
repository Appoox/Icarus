from django.db import models


class AccessControl(models.Model):
    """
    Permission carrier for abilities that have no model of their own.

    Like ``home.AdminReportAccess`` it has no table (``managed = False``) and
    is never instantiated: it only gives these abilities real Django
    permissions, so the Groups screen can hand them to any group.
    """

    class Meta:
        managed = False
        default_permissions = ()
        permissions = [
            ("arrange_homepage", "Can arrange the homepage"),
            ("read_full_archive", "Can read the full archive without a subscription"),
        ]
        verbose_name = "access control"
        verbose_name_plural = "access control"
