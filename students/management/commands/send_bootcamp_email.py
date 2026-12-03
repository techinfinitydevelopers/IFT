"""Top 400 "2-Day Online Idea Bootcamp" (5 & 6 Dec 2026) invite + reminders.

Schedule (IST) — client brief, 2 Dec 2026:
    2 Dec 9:00 PM  -> invite
    3, 4, 5, 6 Dec 11:00 AM -> reminders (same content, "Reminder" subject)

Railway cron (one service, fires 11:00 and 21:00 IST on 2-6 Dec):
    cron:  30 5,15 2-6 12 *
    start: python manage.py send_bootcamp_email
The command checks (date, hour) itself, so off-schedule runs send nothing.

Recipients: every Top 400 student (idea owner + active teammates) with a valid
email. Attachment: IFT_Workshop_Schedule.pptx. Dedup per send via
MilestoneEmailLog key 'boot_<date>' (only successful sends logged → a re-run
retries failures, never double-sends). One mail per address.

    python manage.py send_bootcamp_email --test you@x.com [--slot 2026-12-03]
    python manage.py send_bootcamp_email --dry-run [--slot 2026-12-02]
    python manage.py send_bootcamp_email --slot 2026-12-03   # force a slot (catch-up)
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

TEMPLATE = 'students/results_dec2/bootcamp_top400.html'
ATTACHMENT = Path(__file__).resolve().parent / 'assets' / 'IFT_Workshop_Schedule.pptx'
PPTX_MIME = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'

INVITE = "You’re invited! IFT Idea Bootcamp on 5 and 6 December: your path to the Mumbai finale"
REMINDER = "Reminder: " + INVITE
# (date, IST hour) -> subject
SCHEDULE = {
    (date(2026, 12, 2), 21): INVITE,
    (date(2026, 12, 3), 11): REMINDER,
    (date(2026, 12, 4), 11): REMINDER,
    (date(2026, 12, 5), 11): REMINDER,
    (date(2026, 12, 6), 11): REMINDER,
}
WORKERS = 6


def _slot_for(day):
    for (d, h), subj in SCHEDULE.items():
        if d == day:
            return d, subj
    return None, None


class Command(BaseCommand):
    help = 'Send the Top 400 Idea Bootcamp invite / reminders (2-6 Dec 2026).'

    def add_arguments(self, parser):
        parser.add_argument('--test', help='Send one preview to this address only.')
        parser.add_argument('--slot', help='Force a scheduled date YYYY-MM-DD (testing / catch-up).')
        parser.add_argument('--dry-run', action='store_true', help='Count recipients, send nothing.')

    def handle(self, *args, **opts):
        from accounts.emails import send_branded_email
        attachments = [(ATTACHMENT.name, ATTACHMENT.read_bytes(), PPTX_MIME)]

        if opts.get('slot'):
            day, subject = _slot_for(date.fromisoformat(opts['slot']))
        else:
            now = timezone.localtime()
            subject = SCHEDULE.get((now.date(), now.hour))
            day = now.date()
        if opts.get('test'):
            subj = subject or INVITE
            r = send_branded_email(subj, opts['test'], TEMPLATE, {}, attachments=attachments)
            self.stdout.write(self.style.SUCCESS(f'Preview "{subj}" -> {opts["test"]}: result={r}'))
            return
        if not subject:
            self.stdout.write(f'No bootcamp email scheduled for {timezone.localtime():%Y-%m-%d %H:%M} IST — nothing to send.')
            return

        from students.models import Student
        from admins.models import MilestoneEmailLog
        from students.management.commands.send_top400_result_emails import recipient_sets

        key = f'boot_{day.isoformat()}'
        top, _, _, _ = recipient_sets()
        # + students invited to the resubmit round without being in the Top 400
        from students.models import IdeaSubmission, TeamMembership
        inv = set(IdeaSubmission.objects.filter(resubmit_invited=True).values_list('student_id', flat=True))
        teams = TeamMembership.objects.filter(role='leader', student_id__in=inv).values_list('team_id', flat=True)
        inv |= set(TeamMembership.objects.filter(team_id__in=teams, status='active', student__isnull=False)
                   .values_list('student_id', flat=True))
        top = top | inv
        done = set(MilestoneEmailLog.objects.filter(milestone=key).values_list('student_id', flat=True))
        by_email, no_email = {}, 0
        for st in Student.objects.filter(id__in=top - done).select_related('user'):
            em = (st.user.email or '').strip().lower()
            if not em or '@' not in em:
                no_email += 1
                continue
            by_email.setdefault(em, []).append(st.id)
        jobs = list(by_email.items())
        self.stdout.write(f'[{key}] "{subject}" mails={len(jobs)} top400_students={len(top)} '
                          f'already_sent={len(done & top)} no_email={no_email}')
        if opts['dry_run'] or not jobs:
            return

        def send(job):
            email, ids = job
            close_old_connections()
            try:
                if send_branded_email(subject, email, TEMPLATE, {}, attachments=attachments):
                    MilestoneEmailLog.objects.bulk_create(
                        [MilestoneEmailLog(student_id=i, milestone=key) for i in ids], ignore_conflicts=True)
                    return True
                return False
            except Exception:
                return False
            finally:
                close_old_connections()

        ok = fail = 0
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for r in pool.map(send, jobs):
                ok += r
                fail += (not r)
        self.stdout.write(self.style.SUCCESS(f'[{key}] sent={ok} failed={fail}'))
