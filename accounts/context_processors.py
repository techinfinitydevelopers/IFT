def vapid_public_key(request):
    """Expose the VAPID public key to templates for Web Push subscription."""
    from django.conf import settings
    return {'vapid_public_key': getattr(settings, 'VAPID_PUBLIC_KEY', '')}


def bulk_upload_flag(request):
    """Show the bulk-student-upload sidebar nav item only when the feature flag
    is on AND the user is super-admin/staff — never for viewer/tce/students
    (mirrors admins.views.is_bulk_admin, which gates the actual pages)."""
    from django.conf import settings
    show = False
    if getattr(settings, 'BULK_STUDENT_UPLOAD_ENABLED', False):
        user = getattr(request, 'user', None)
        if user is not None and getattr(user, 'is_authenticated', False):
            profile = getattr(user, 'profile', None)
            role = getattr(profile, 'role', None) if profile is not None else None
            if role not in ('viewer', 'tce') and (user.is_staff or user.is_superuser):
                show = True
    return {'bulk_student_upload_enabled': show}


def launch_confetti(request):
    """Show launch-day celebratory confetti from 29 Jul 2026 11:00 AM IST onwards.

    Server-side gate so all users get a consistent trigger regardless of their
    device clock. The once-per-user behaviour is handled client-side via
    localStorage in templates/partials/launch_confetti.html.
    """
    # Temporarily disabled. Set _ENABLED = True to bring the confetti back.
    _ENABLED = False
    if not _ENABLED:
        return {'launch_confetti_active': False}
    from datetime import datetime
    from django.utils import timezone
    try:
        launch = timezone.make_aware(datetime(2026, 7, 29, 11, 0, 0))
        return {'launch_confetti_active': timezone.now() >= launch}
    except Exception:
        return {'launch_confetti_active': False}


def _visibility_for_role(role, user=None):
    role_map = {
        'student': 'students',
        'school': 'schools',
        'jury': 'evaluators',
        'superadmin': 'admins',
    }
    vis = role_map.get(role, 'students')
    out = ['all', vis]
    if vis == 'students' and user is not None:
        out += student_result_audiences(user)
    return out


def student_result_audiences(user):
    """Extra announcement audiences a student belongs to: 'top100' (final
    Top 100 list) and/or 'top400' (Top 400 + resubmit-invited) — via their own
    idea or their team leader's."""
    try:
        from students.models import TeamMembership, IdeaSubmission
        student = getattr(user, 'student_profile', None)
        if student is None:
            return []
        owners = {student.id}
        m = TeamMembership.objects.filter(student=student, status='active').select_related('team').first()
        if m:
            lead = m.team.memberships.filter(role='leader').values_list('student_id', flat=True).first()
            if lead:
                owners.add(lead)
        subs = IdeaSubmission.objects.filter(student_id__in=owners)
        out = []
        if subs.filter(ai_evaluation__is_top_100=True).exists():
            out.append('top100')
        from django.db.models import Q
        if subs.filter(Q(ai_evaluation__is_top_400=True) | Q(resubmit_invited=True)).exists():
            out.append('top400')
        return out
    except Exception:
        return []


def unread_notification_count(request):
    if request.user.is_authenticated:
        try:
            from students.models import Notification
            from admins.models import Content
            profile = getattr(request.user, 'profile', None)
            role = getattr(profile, 'role', 'student')
            read_at = getattr(profile, 'announcements_read_at', None)
            vis = _visibility_for_role(role, request.user)
            notif_count = Notification.objects.filter(user=request.user, is_read=False).count()
            # Only count announcements the user hasn't cleared yet.
            content_qs = Content.objects.filter(status='published', visibility__in=vis)
            # A newly-registered user must not see announcements posted before they
            # joined — floor everything by their account creation time.
            joined = getattr(request.user, 'date_joined', None)
            if joined:
                content_qs = content_qs.filter(created_at__gte=joined)
            unread_content_qs = content_qs
            if read_at:
                unread_content_qs = content_qs.filter(created_at__gt=read_at)
            content_count = unread_content_qs.count()
            recent_notifs = list(Notification.objects.filter(user=request.user).order_by('-created_at')[:5])
            recent_content = list(content_qs.order_by('-created_at')[:5])
            combined = []
            for n in recent_notifs:
                combined.append({'type': 'notif', 'id': n.id, 'content_id': None, 'is_announcement': False, 'title': n.title, 'message': n.message, 'icon': n.icon or 'notifications', 'is_read': n.is_read, 'created_at': n.created_at, 'notif_type': n.notification_type})
            icon_map = {'announcement': 'campaign', 'training': 'event', 'faq': 'quiz'}
            for c in recent_content:
                c_read = bool(read_at and c.created_at <= read_at)
                combined.append({'type': 'content', 'id': None, 'content_id': c.id, 'is_announcement': c.content_type == 'announcement', 'title': c.title, 'message': c.body or c.subtitle or '', 'icon': icon_map.get(c.content_type, 'campaign'), 'is_read': c_read, 'created_at': c.created_at, 'notif_type': c.content_type})
            combined.sort(key=lambda x: x['created_at'], reverse=True)
            return {
                'unread_notification_count': notif_count + content_count,
                'header_notifications_combined': combined[:5],
            }
        except Exception:
            pass
    return {'unread_notification_count': 0, 'header_notifications_combined': []}


def user_role(request):
    if request.user.is_authenticated:
        try:
            return {'user_role': request.user.profile.role}
        except Exception:
            return {'user_role': 'student'}
    return {'user_role': None}


def student_has_submission(request):
    if request.user.is_authenticated:
        try:
            profile = request.user.profile
            if profile.role == 'student':
                from students.models import IdeaSubmission, TeamMembership
                student = request.user.student_profile
                has_sub = IdeaSubmission.objects.filter(student=student).exists()
                membership = TeamMembership.objects.filter(student=student).first()
                is_member = bool(membership and membership.role != 'leader')
                return {'student_has_submission': has_sub, 'student_is_team_member': is_member}
        except Exception:
            pass
    return {'student_has_submission': False, 'student_is_team_member': False}


def registration_open(request):
    """False once self-registration is closed -> templates show the
    'That's a Wrap' popup instead of opening the sign-up forms."""
    from django.conf import settings
    return {'registration_open': getattr(settings, 'REGISTRATION_OPEN', False)}
