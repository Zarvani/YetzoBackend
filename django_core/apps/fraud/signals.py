from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import FraudFlag
from django.contrib.auth import get_user_model

User = get_user_model()

@receiver(post_save, sender=FraudFlag)
def check_fraud_threshold(sender, instance, created, **kwargs):
    if created and instance.user_id:
        # Count open fraud flags for this user
        open_flags_count = FraudFlag.objects.filter(
            user_id=instance.user_id,
            status='OPEN'
        ).count()
        
        # Suspend non-staff account if 3 or more flags
        if open_flags_count >= 3:
            try:
                user = User.objects.select_related('role').get(id=instance.user_id)
                is_privileged = user.is_staff or user.is_superuser or (
                    user.role and user.role.name in ('ADMIN', 'SUPER_ADMIN', 'OPERATIONS_MANAGER')
                )
                if not is_privileged:
                    user.is_active = False
                    user.save(update_fields=['is_active'])
            except User.DoesNotExist:
                pass
