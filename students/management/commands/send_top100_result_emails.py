"""Top 100 result emails (client PDF "TOP 100 Emails.pdf") — 4 mails:

  student_top100  -> students of the final Top 100 ideas (owner + active teammates)
  school_top100   -> schools with >=1 Top 100 student
  student_not100  -> Top 400 students NOT in the final list + the resubmit-invited
                     students (owner + active teammates)
  school_not100   -> schools of those students that have no Top 100 student

Refuses to send until the Top 100 is RELEASED (so the portal shows it first).
Dedup via MilestoneEmailLog / RecurringEmailLog (keys below); only successful
sends are logged, so a re-run retries failures and never double-sends.

    python manage.py send_top100_result_emails --dry-run
    python manage.py send_top100_result_emails --only student_top100
    python manage.py send_top100_result_emails
"""
from concurrent.futures import ThreadPoolExecutor

from django.core.management.base import BaseCommand
from django.db import close_old_connections

T = 'students/top100_mails/'
KINDS = {
    'student_top100': ("Congratulations! You've Made It to the TOP 100 – India’s Future Tycoons Season 6! \U0001F389",
                       T + 'student_top100.html', 'res_top100'),
    'school_top100': ("Congratulations! Your Students Are in the TOP 100 – India’s Future Tycoons Season 6! \U0001F389",
                      T + 'school_top100.html', 'res_top100_school'),
    'student_not100': ("Your IFT Season 6 Journey Continues! Keep Innovating, Future Tycoon! \U0001F680",
                       T + 'student_not100.html', 'res_not100'),
    'school_not100': ("IFT Season 6: Celebrating Your School’s Innovation Journey – The Journey Continues! \U0001F680",
                      T + 'school_not100.html', 'res_not100_school'),
}
ORDER = ['student_top100', 'school_top100', 'student_not100', 'school_not100']
WORKERS = 6


def _with_team(owner_ids):
    from students.models import TeamMembership
    ids = set(owner_ids)
    teams = TeamMembership.objects.filter(role='leader', student_id__in=ids).values_list('team_id', flat=True)
    ids |= set(TeamMembership.objects.filter(team_id__in=teams, status='active', student__isnull=False)
               .values_list('student_id', flat=True))
    return ids


def recipient_sets():
    from django.db.models import Q
    from ai_assistant.models import AIEvaluation
    from students.models import Student
    from admins.views import _excluded_students_q
    top_owner = set(AIEvaluation.objects.filter(is_top_100=True).values_list('submission__student_id', flat=True))
    pool_owner = set(AIEvaluation.objects.filter(Q(is_top_400=True) | Q(submission__resubmit_invited=True))
                     .values_list('submission__student_id', flat=True))
    top = _with_team(top_owner)
    others = _with_team(pool_owner) - top
    valid = set(Student.objects.filter(id__in=top | others, user__is_active=True)
                .exclude(_excluded_students_q()).values_list('id', flat=True))
    top &= valid
    others &= valid
    school_of = dict(Student.objects.filter(id__in=valid, school__isnull=False).values_list('id', 'school_id'))
    top_schools = {school_of[s] for s in top if s in school_of}
    other_schools = {school_of[s] for s in others if s in school_of} - top_schools
    return top, others, top_schools, other_schools


class Command(BaseCommand):
    help = 'Send the Top 100 / not-Top 100 result emails (students + schools).'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--only', choices=ORDER)
        parser.add_argument('--test', help='Send all 4 (or --only) to this address only.')

    def handle(self, *args, **opts):
        from accounts.emails import send_branded_email
        kinds = [opts['only']] if opts.get('only') else ORDER
        if opts.get('test'):
            for k in kinds:
                subj, tpl, _ = KINDS[k]
                self.stdout.write(f'Preview {k}: {send_branded_email(subj, opts["test"], tpl, {})}')
            return
        from admins.models import ResultsRelease
        if not ResultsRelease.top100_live() and not opts['dry_run']:
            self.stdout.write(self.style.ERROR('Top 100 is NOT released yet — refusing to send.'))
            return
        from django.db import connection
        if not opts['dry_run'] and connection.vendor == 'postgresql':
            with connection.cursor() as cur:
                cur.execute('SELECT pg_try_advisory_lock(%s)', [740100])
                if not cur.fetchone()[0]:
                    self.stdout.write(self.style.WARNING('Another Top 100 mail run is in progress — exiting.'))
                    return
        top, others, top_s, other_s = recipient_sets()
        self.stdout.write(f'students: top100={len(top)} not100={len(others)} | schools: top100={len(top_s)} not100={len(other_s)}')
        for k in kinds:
            if k.startswith('student'):
                self._students(k, top if k == 'student_top100' else others, opts['dry_run'])
            else:
                self._schools(k, top_s if k == 'school_top100' else other_s, opts['dry_run'])

    def _run(self, kind, jobs, fn):
        ok = fail = 0
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for r in pool.map(fn, jobs):
                ok += r; fail += (not r)
        self.stdout.write(self.style.SUCCESS(f'[{kind}] sent={ok} failed={fail}'))

    def _students(self, kind, ids, dry):
        from students.models import Student
        from admins.models import MilestoneEmailLog
        from accounts.emails import send_branded_email
        subj, tpl, key = KINDS[kind]
        done = set(MilestoneEmailLog.objects.filter(milestone=key).values_list('student_id', flat=True))
        by_email, no_email = {}, 0
        for st in Student.objects.filter(id__in=ids - done).select_related('user'):
            em = (st.user.email or '').strip().lower()
            if not em or '@' not in em:
                no_email += 1; continue
            by_email.setdefault(em, []).append(st.id)
        jobs = list(by_email.items())
        self.stdout.write(f'[{kind}] mails={len(jobs)} already_sent={len(done & ids)} no_email={no_email}')
        if dry or not jobs:
            return

        def send(job):
            em, sids = job
            close_old_connections()
            try:
                if send_branded_email(subj, em, tpl, {}):
                    MilestoneEmailLog.objects.bulk_create([MilestoneEmailLog(student_id=i, milestone=key) for i in sids],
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
        from students.management.commands.send_top400_result_emails import _school_emails
        subj, tpl, key = KINDS[kind]
        done = set(RecurringEmailLog.objects.filter(email_key=key).values_list('school_id', flat=True))
        jobs, no_email = [], 0
        for sc in School.objects.filter(id__in=ids - done).exclude(_excluded_schools_q()).select_related('user'):
            ems = _school_emails(sc)
            if ems: jobs.append((sc.id, ems))
            else: no_email += 1
        self.stdout.write(f'[{kind}] mails={len(jobs)} already_sent={len(done & ids)} no_email={no_email}')
        if dry or not jobs:
            return
        today = timezone.localdate()

        def send(job):
            sid, ems = job
            close_old_connections()
            try:
                if send_branded_email(subj, ems, tpl, {}):
                    RecurringEmailLog.objects.get_or_create(school_id=sid, email_key=key, sent_date=today)
                    return True
                return False
            except Exception:
                return False
            finally:
                close_old_connections()
        self._run(kind, jobs, send)
