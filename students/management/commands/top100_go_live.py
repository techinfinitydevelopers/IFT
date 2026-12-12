"""Scheduled Top 100 announcement — 13 Dec 2026, 11:00 AM IST.

Railway cron (one-shot):  30 5 13 12 *   (05:30 UTC = 11:00 IST)
    start: python manage.py top100_go_live

1. Releases the Top 100 (the client's final list already marked is_top_100 by
   `set_top100_list`) — students/schools see "TOP 100", no ranks.
2. Sends the 4 Top 100 result emails (send_top100_result_emails; deduped,
   safe to re-run).

Safety: only acts on 13 Dec 2026 between 11:00 and 11:59 IST (use --force for a
manual run), and refuses if the Top 400 is not released or the final list is
not exactly the expected size.

    python manage.py top100_go_live --dry-run
    python manage.py top100_go_live --force          # manual catch-up
"""
from datetime import date

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

GO_LIVE_DAY = date(2026, 12, 13)
GO_LIVE_HOUR = 11
EXPECTED = 102


class Command(BaseCommand):
    help = 'Release the final Top 100 and send the Top 100 result emails (scheduled 13 Dec 11 AM IST).'

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true', help='Run now regardless of date/time.')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, force, dry_run, **opts):
        from admins.models import ResultsRelease
        from ai_assistant.models import AIEvaluation

        now = timezone.localtime()
        if not force and not (now.date() == GO_LIVE_DAY and now.hour == GO_LIVE_HOUR):
            self.stdout.write(f'Not the go-live slot ({now:%Y-%m-%d %H:%M} IST) — nothing done.')
            return

        rel = ResultsRelease.load()
        n = AIEvaluation.objects.filter(is_top_100=True).count()
        self.stdout.write(f'Top 400 released={rel.is_published} | final Top 100 list={n} | already live={rel.top100_published}')
        if not rel.is_published:
            self.stdout.write(self.style.ERROR('Top 400 is not released — aborting.'))
            return
        if n != EXPECTED:
            self.stdout.write(self.style.ERROR(f'Final list has {n} ideas, expected {EXPECTED} — aborting (nothing released, no emails).'))
            return
        if dry_run:
            self.stdout.write('Dry run — would release and send emails.')
            call_command('send_top100_result_emails', dry_run=True)
            from admins.views import _certificate_recipients
            self.stdout.write(f"certificates: top100={len(_certificate_recipients('top100'))} (only after release) "
                              f"school_champion={len(_certificate_recipients('school_champion'))}")
            return

        if not rel.top100_published:
            rel.top100_published = True
            rel.top100_published_at = timezone.now()
            rel.save(update_fields=['top100_published', 'top100_published_at'])
            self.stdout.write(self.style.SUCCESS(f'TOP 100 RELEASED at {timezone.localtime():%H:%M:%S} IST ({n} ideas).'))
        call_command('send_top100_result_emails')
        self._certificates()
        self.stdout.write(self.style.SUCCESS('Top 100 go-live complete.'))

    def _certificates(self):
        """Top 100 certificate to every Top 100 student (incl. teammates) and the
        Top 100 Schools certificate to their schools. Skips already-sent."""
        from admins.views import _certificate_recipients, _sent_entity_keys, _send_certificate
        for cert in ('top100', 'school_champion'):
            rec = _certificate_recipients(cert)
            done = _sent_entity_keys(cert)
            todo = [r for r in rec if (r['kind'], r['entity_id']) not in done]
            ok = fail = 0
            for r in todo:
                try:
                    res = _send_certificate(cert, r['name'], r['email'], student=r['student'],
                                            school=r['school'], sent_by=None, is_test=False)
                    good = res[0] if isinstance(res, tuple) else bool(res)
                except Exception as e:
                    good = False
                    self.stdout.write(f'  cert {cert} error {r["email"]}: {e!r}'[:200])
                ok += good; fail += (not good)
            self.stdout.write(self.style.SUCCESS(f'[cert {cert}] sent={ok} failed={fail} skipped={len(rec) - len(todo)}'))
