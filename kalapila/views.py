import json
from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse, HttpResponseForbidden, HttpResponseBadRequest
from django.contrib.auth.decorators import login_required
from django.template.loader import render_to_string
from django.core.mail import send_mail
from django.conf import settings
from wagtail.models import Page, Site
from channels.layers import get_channel_layer
from asgiref.sync import async_to_sync
from home.permissions import (
    COMMENT_MODERATION_PERMISSION,
    can_delete_any_comment,
    can_moderate_comments,
    users_with_permission,
)
from .models import Comment, CommentReport, CommentSettings, DashboardNotification, CommentNotificationPreference, UserNotification


def _display_name(user):
    """Never the phone number: these names go into staff notifications and emails."""
    return user.name or f"Reader #{user.pk}"


def _notification_recipients():
    """
    People who moderate comments ("Moderate comments" in Settings -> Groups,
    and superusers) and haven't muted comment notifications.
    """
    opted_out_ids = CommentNotificationPreference.objects.filter(
        receive_notifications=False
    ).values_list('user_id', flat=True)
    return users_with_permission(COMMENT_MODERATION_PERMISSION).exclude(id__in=opted_out_ids)


def _push_dashboard_notifications(recipients, comment, message):
    """One stored notification per staff member, pushed to that member only."""
    from .consumers import staff_notification_group

    channel_layer = get_channel_layer()
    page_url = f"{comment.page.url}#comment-{comment.pk}" if comment.page else "#"
    # DashboardNotification.message is varchar(255); a long title or name
    # would otherwise turn the reader's comment post into a 500.
    message = message if len(message) <= 255 else message[:254] + "…"
    for staff in recipients:
        notification = DashboardNotification.objects.create(
            user=staff, comment=comment, message=message,
        )
        async_to_sync(channel_layer.group_send)(
            staff_notification_group(staff.pk),
            {
                "type": "send_notification",
                "notification": {
                    "id": notification.id,
                    "message": notification.message,
                    "url": f"/admin/comments/edit/{comment.pk}/",
                    "page_url": page_url,
                },
            },
        )


@login_required
def post_comment(request):
    if request.method != 'POST':
        return HttpResponseBadRequest("Only POST method allowed.")

    if not getattr(request.user, 'can_comment', True):
        return JsonResponse({
            "status": "error",
            "message": "Commenting has been disabled for your account."
        }, status=403)

    page_id = request.POST.get('page_id')
    body = request.POST.get('body', '').strip()
    parent_id = request.POST.get('parent_id')

    if not page_id or not body:
        return JsonResponse({
            "status": "error",
            "message": "Page ID and comment body are required."
        }, status=400)

    if len(body) > 3000:
        return JsonResponse({
            "status": "error",
            "message": "Comment body cannot exceed 3000 characters."
        }, status=400)

    page = get_object_or_404(Page, pk=page_id)
    
    # Resolve parent if present
    parent_comment = None
    if parent_id:
        try:
            parent_comment = Comment.objects.get(pk=parent_id, page=page)
        except Comment.DoesNotExist:
            return JsonResponse({
                "status": "error",
                "message": "Parent comment does not exist."
            }, status=400)

    # Check moderation settings
    site = Site.find_for_request(request)
    comment_settings = CommentSettings.for_site(site)
    
    is_approved = True
    if comment_settings:
        if comment_settings.global_premoderation or comment_settings.premoderated_pages.filter(pk=page.pk).exists():
            is_approved = False

    # Create the comment
    comment = Comment.objects.create(
        page=page,
        user=request.user,
        parent=parent_comment,
        body=body,
        is_approved=is_approved
    )

    # Trigger notifications for staff (who haven't muted them)
    notified_staff = _notification_recipients()

    # 1. Dashboard notifications. Plain text: the toast and the admin list
    # both escape on display (escaping here too showed "&amp;" to admins).
    commenter_name = _display_name(request.user)
    _push_dashboard_notifications(
        notified_staff, comment, f"New comment by {commenter_name} on '{page.title}'"
    )

    # 2. Send Emails
    recipient_emails = [staff.email for staff in notified_staff if staff.email]
    if recipient_emails:
        subject = f"New Comment on {page.title}"
        
        # Build direct moderation link (Snippet ViewSet admin path)
        admin_url = f"{request.scheme}://{request.get_host()}/admin/comments/edit/{comment.pk}/"
        
        email_body = (
            f"A new comment has been posted by {commenter_name} on the page '{page.title}'.\n\n"
            f"Comment Content:\n\"{body}\"\n\n"
            f"Moderate here: {admin_url}"
        )
        try:
            send_mail(
                subject,
                email_body,
                settings.DEFAULT_FROM_EMAIL or 'noreply@icarus.com',
                recipient_emails,
                fail_silently=True
            )
        except Exception:
            pass

    if is_approved:
        # CORRECTION: Added request=request as a keyword argument.
        # This forces Django to run context processors so variables like {{ user }}
        # are injected into the template, making the delete and report buttons visible.
        
        # Render the newly created comment using the partial template
        html = render_to_string('kalapila/comment_single.html', {
            'comment': comment,
        }, request=request) 
        
        channel_layer = get_channel_layer()
        async_to_sync(channel_layer.group_send)(
            f'page_comments_{page.id}',
            {
                'type': 'send_comment',
                'html': html,
                'parent_id': parent_id,
                'comment_id': comment.id
            }
        )

        return JsonResponse({
            "status": "success",
            "html": html,
            "comment_id": comment.id,
            "parent_id": parent_id
        })
    else:
        return JsonResponse({
            "status": "pending_approval",
            "message": "Your comment is awaiting moderation before it goes live."
        })

@login_required
def delete_comment(request, pk):
    if request.method != 'POST':
        return HttpResponseBadRequest("Only POST method allowed.")

    comment = get_object_or_404(Comment, pk=pk)
    
    # Only the author, or someone who may delete any comment ("Moderate
    # comments" in Settings -> Groups), can delete it.
    if request.user != comment.user and not can_delete_any_comment(request.user):
        return JsonResponse({
            "status": "error",
            "message": "You do not have permission to delete this comment."
        }, status=403)

    deleted_by_author = request.user == comment.user
    comment.deleted_by_author = deleted_by_author

    comment.is_removed = True
    comment.save()

    channel_layer = get_channel_layer()
    async_to_sync(channel_layer.group_send)(
        f'page_comments_{comment.page_id}',
        {
            'type': 'delete_comment',
            'comment_id': comment.id,
            'deleted_by_author': deleted_by_author
        }
    )

    return JsonResponse({
        "status": "success",
        "message": "Comment was successfully removed.",
        "deleted_by_author": deleted_by_author
    })

@login_required
def report_comment(request, pk):
    if request.method != 'POST':
        return HttpResponseBadRequest("Only POST method allowed.")

    comment = get_object_or_404(Comment, pk=pk)
    
    # Create or get report
    report, created = CommentReport.objects.get_or_create(
        comment=comment,
        user=request.user
    )
    if not created:
        # The same reader flagging the same comment again: already reported,
        # don't notify (and email) every staff member a second time.
        return JsonResponse({
            "status": "success",
            "message": "Comment has been reported."
        })

    # Trigger admin notifications when a comment is flagged
    notified_staff = _notification_recipients()

    reporter_name = _display_name(request.user)
    comment_author = _display_name(comment.user)

    # 1. Create Dashboard Notification
    _push_dashboard_notifications(
        notified_staff, comment,
        f"Comment by {comment_author} on '{comment.page.title}' was flagged by {reporter_name}!",
    )

    # 2. Send email notification
    recipient_emails = [staff.email for staff in notified_staff if staff.email]
    if recipient_emails:
        subject = f"Comment Flagged on {comment.page.title}"
        admin_url = f"{request.scheme}://{request.get_host()}/admin/comments/edit/{comment.pk}/"
        email_body = (
            f"The following comment has been flagged as inappropriate by {reporter_name}.\n\n"
            f"Comment Content:\n\"{comment.body}\"\n\n"
            f"Moderate here: {admin_url}"
        )
        try:
            send_mail(
                subject,
                email_body,
                settings.DEFAULT_FROM_EMAIL or 'noreply@icarus.com',
                recipient_emails,
                fail_silently=True
            )
        except Exception:
            pass
    
    return JsonResponse({
        "status": "success",
        "message": "Comment has been reported."
    })

def admin_notifications(request):
    if not can_moderate_comments(request.user):
        return HttpResponseForbidden("Access Denied.")

    notifications = DashboardNotification.objects.filter(
        user=request.user,
        is_read=False
    ).select_related('comment', 'comment__page')

    count = notifications.count()
    if count == 0:
        return JsonResponse({"notifications": [], "count": 0})

    data = []
    for n in notifications:
        # Construct the target URL with a hash anchor pointing to the comment ID
        page_url = "#"
        if n.comment and n.comment.page:
            page_url = f"{n.comment.page.url}#comment-{n.comment.pk}"

        data.append({
            "id": n.id,
            "message": n.message,
            # Link directly to the Wagtail Snippets moderation module
            "url": f"/admin/snippets/kalapila/comment/edit/{n.comment.pk}/" if n.comment else "#",
            "page_url": page_url
        })

    return JsonResponse({"notifications": data, "count": count})

@login_required
def mark_notification_read(request, pk):
    if not can_moderate_comments(request.user):
        return HttpResponseForbidden("Access Denied.")
        
    if request.method != 'POST':
        return HttpResponseBadRequest("Only POST method allowed.")

    notification = get_object_or_404(DashboardNotification, pk=pk, user=request.user)
    notification.is_read = True
    notification.save()
    return JsonResponse({"status": "success"})