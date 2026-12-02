"""2 Dec 2026 Top 400 result emails (client brief, Dec 2026) — 4 mails:

  student_top400  -> students of Top 400 ideas (submitter + active teammates)
  school_top400   -> schools with >=1 Top 400 student
  student_not400  -> every other participating student (has a published idea,
                     as submitter or active teammate)
  school_not400   -> every other school with >=1 participating student

Triggered automatically when the admin clicks Finalise & Release on the
Rankings page (admins.views._start_result_emails, detached process). Can also be
re-run manually to retry failures: python manage.py send_top400_result_emails

Safety:
- Refuses to send unless the Top 400 results are RELEASED (ResultsRelease
  live) — so ranks are visible on the portal before anyone is told.
- Dedup: students via MilestoneEmailLog (keys below), schools via
  RecurringEmailLog. Only successful sends are logged -> re-run retries
  failures and never double-sends.
- One mail per address (siblings / shared parent email share one mail).

    python manage.py send_top400_result_emails --dry-run
    python manage.py send_top400_result_emails --test you@x.com [--kind student_top400]
    python manage.py send_top400_result_emails --only school_top400
"""
from concurrent.futures import ThreadPoolExecutor

from django.core.management.base import BaseCommand
from django.db import close_old_connections

KINDS = {
    'student_top400': ("You've Made It to the TOP 400! Get Ready for the Next Big Leap!",
                       'students/results_dec2/student_top400.html', 'res_top400'),
    'school_top400': ('A Proud Milestone for Your School! Your Students Make It to the TOP 400!',
                      'students/results_dec2/school_top400.html', 'res_top400_school'),
    'student_not400': ("IFT Season 6 | Your Journey, Your Learnings & What's Next!",
                       'students/results_dec2/student_not400.html', 'res_not400'),
    'school_not400': ("IFT Season 6 | Celebrating the Journey, Learnings & What's Next!",
                      'students/results_dec2/school_not400.html', 'res_not400_school'),
}
ORDER = ['student_top400', 'school_top400', 'student_not400', 'school_not400']
WORKERS = 6


def _name(user):
    return (user.first_name or '').strip().title() or 'Student'


def _school_emails(school):
    seen, out = set(), []
    for e in (school.contact_email, school.principal_email, school.coordinator_email,
              school.user.email if school.user else ''):
        e = (e or '').strip().lower()
        if e and '@' in e and e not in seen:
            seen.add(e)
            out.append(e)
    return out


def recipient_sets():
    """Return (top400_student_ids, other_student_ids, top400_school_ids, other_school_ids)."""
    from students.models import IdeaSubmission, TeamMembership, Student
    from admins.views import _excluded_students_q

    subs = (IdeaSubmission.objects.exclude(status='draft')
            .values_list('student_id', 'ai_evaluation__is_top_400'))
    submitter_top = {}
    for sid, top in subs:
        submitter_top[sid] = submitter_top.get(sid, False) or bool(top)

    # Expand each submitter to their leader-team's active members.
    team_of = dict(TeamMembership.objects.filter(role='leader', student_id__in=submitter_top)
                   .values_list('student_id', 'team_id'))
    members = {}
    for tid, sid in (TeamMembership.objects.filter(team_id__in=set(team_of.values()),
                                                   status='active', student__isnull=False)
                     .values_list('team_id', 'student_id')):
        members.setdefault(tid, set()).add(sid)

    top, participants = set(), set()
    for sid, is_top in submitter_top.items():
        group = members.get(team_of.get(sid), set()) | {sid}
        participants |= group
        if is_top:
            top |= group

    valid = set(Student.objects.filter(id__in=participants, user__is_active=True)
                .exclude(_excluded_students_q()).values_list('id', flat=True))
    top &= valid
    others = (participants & valid) - top

    school_of = dict(Student.objects.filter(id__in=valid, school__isnull=False)
                     .values_list('id', 'school_id'))
    top_schools = {school_of[s] for s in top if s in school_of}
    other_schools = {school_of[s] for s in others if s in school_of} - top_schools
    return top, others, top_schools, other_schools


class Command(BaseCommand):
    help = 'Send the 2 Dec Top 400 / not-Top 400 result emails to students and schools.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Count recipients, send nothing.')
        parser.add_argument('--test', help='Send one preview to this address only.')
        parser.add_argument('--kind', choices=ORDER, default='student_top400', help='Template for --test.')
        parser.add_argument('--only', choices=ORDER, help='Send just this one of the 4 mails.')

    def handle(self, *args, **opts):
        from accounts.emails import send_branded_email

        if opts.get('test'):
            subject, template, _ = KINDS[opts['kind']]
            r = send_branded_email(subject, opts['test'], template, {'name': 'Student'})
            self.stdout.write(self.style.SUCCESS(f'Preview {opts["kind"]} -> {opts["test"]}: result={r}'))
            return

        from admins.models import ResultsRelease
        if not ResultsRelease.is_live() and not opts['dry_run']:
            self.stdout.write(self.style.ERROR(
                'Top 400 results are NOT released yet — refusing to send. '
                'Release from Super Admin > Rankings first, then re-run.'))
            return

        # One sender at a time (release click + manual re-run could overlap).
        from django.db import connection
        if not opts['dry_run'] and connection.vendor == 'postgresql':
            with connection.cursor() as cur:
                cur.execute('SELECT pg_try_advisory_lock(%s)', [740400])
                if not cur.fetchone()[0]:
                    self.stdout.write(self.style.WARNING('Another result-email run is in progress — exiting.'))
                    return

        top, others, top_schools, other_schools = recipient_sets()
        self.stdout.write(f'students: top400={len(top)} not400={len(others)} | '
                          f'schools: top400={len(top_schools)} not400={len(other_schools)}')

        for kind in ([opts['only']] if opts.get('only') else ORDER):
            if kind.startswith('student'):
                self._students(kind, top if kind == 'student_top400' else others, opts['dry_run'])
            else:
                self._schools(kind, top_schools if kind == 'school_top400' else other_schools,
                              opts['dry_run'])

    def _run(self, kind, jobs, sender):
        ok = fail = 0
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for r in pool.map(sender, jobs):
                ok += r
                fail += (not r)
        self.stdout.write(self.style.SUCCESS(f'[{kind}] sent={ok} failed={fail}'))

    def _students(self, kind, ids, dry):
        from students.models import Student
        from admins.models import MilestoneEmailLog
        from accounts.emails import send_branded_email

        subject, template, key = KINDS[kind]
        done = set(MilestoneEmailLog.objects.filter(milestone=key).values_list('student_id', flat=True))
        by_email = {}
        no_email = 0
        for st in Student.objects.filter(id__in=ids - done).select_related('user').order_by('id'):
            email = (st.user.email or '').strip().lower()
            if not email or '@' not in email:
                no_email += 1
                continue
            by_email.setdefault(email, {'name': _name(st.user), 'ids': []})['ids'].append(st.id)
        jobs = [(e, v['name'], v['ids']) for e, v in by_email.items()]
        self.stdout.write(f'[{kind}] mails={len(jobs)} already_sent={len(done & ids)} no_email={no_email}')
        if dry or not jobs:
            return

        def send(job):
            email, name, sids = job
            close_old_connections()
            try:
                if send_branded_email(subject, email, template, {'name': name}):
                    MilestoneEmailLog.objects.bulk_create(
                        [MilestoneEmailLog(student_id=i, milestone=key) for i in sids],
                        ignore_conflicts=True)
                    return True
                return False
            except Exception:
                return False
            finally:
                close_old_connections()

        self._run(kind, jobs, send)

    def _schools(self, kind, ids, dry):
        from django.utils import timezone
        from students.models import School
        from admins.models import RecurringEmailLog
        from admins.views import _excluded_schools_q
        from accounts.emails import send_branded_email

        subject, template, key = KINDS[kind]
        done = set(RecurringEmailLog.objects.filter(email_key=key).values_list('school_id', flat=True))
        jobs, no_email = [], 0
        for sc in (School.objects.filter(id__in=ids - done).exclude(_excluded_schools_q())
                   .select_related('user').order_by('id')):
            emails = _school_emails(sc)
            if emails:
                jobs.append((sc.id, emails))
            else:
                no_email += 1
        self.stdout.write(f'[{kind}] mails={len(jobs)} already_sent={len(done & ids)} no_email={no_email}')
        if dry or not jobs:
            return
        today = timezone.localdate()

        def send(job):
            sid, emails = job
            close_old_connections()
            try:
                if send_branded_email(subject, emails, template, {}):
                    RecurringEmailLog.objects.get_or_create(school_id=sid, email_key=key, sent_date=today)
                    return True
                return False
            except Exception:
                return False
            finally:
                close_old_connections()

        self._run(kind, jobs, send)
