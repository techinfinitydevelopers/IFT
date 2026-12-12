"""Mark the client's FINAL Top 100 list (Excel/CSV) as is_top_100.

The client selects the Top 100 themselves (it is not the AI's best 100), so
this command matches each sheet row to a Top 400 idea and sets
AIEvaluation.is_top_100 = True for exactly those ideas (False for everyone
else). The Top 400 flags are never touched, so the full history stays:
is_top_400 = who was announced in the Top 400, is_top_100 = the final list.

Nothing is released or emailed here — release is the separate "Release Top 100"
button; emails are sent separately later.

Sheet columns used: "Idea Name", "Student Name" (and "School" as tie-break).

    python manage.py set_top100_list "/path/102 Resubmitted Ideas.xlsx" --dry-run
    python manage.py set_top100_list "/path/102 Resubmitted Ideas.xlsx"
"""
import csv
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


def _norm(x):
    return re.sub(r'[^a-z0-9]+', ' ', str(x or '').lower()).strip()


def _read_rows(path):
    if path.lower().endswith(('.xlsx', '.xlsm')):
        import openpyxl
        ws = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
        hdr = [str(h or '').strip() for h in rows[0]]
        return [dict(zip(hdr, r)) for r in rows[1:] if any(c not in (None, '') for c in r)]
    with open(path, encoding='utf-8-sig') as f:
        return [r for r in csv.DictReader(f) if any((v or '').strip() for v in r.values())]


class Command(BaseCommand):
    help = "Mark the client's final Top 100 list (Excel/CSV) as is_top_100 (no release, no emails)."

    def add_arguments(self, parser):
        parser.add_argument('path')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, path, dry_run, **opts):
        from ai_assistant.models import AIEvaluation
        rows = _read_rows(path)
        if not rows:
            raise CommandError('Sheet is empty.')

        pool = list(AIEvaluation.objects.filter(is_top_400=True)
                    .select_related('submission__student__user', 'submission__student__school'))
        by_title_name, by_title, by_name_school = {}, {}, {}
        for e in pool:
            s = e.submission
            t, n = _norm(s.title), _norm(s.student.user.get_full_name())
            sc = _norm(s.student.school_display_name)
            by_title_name.setdefault((t, n), []).append(e)
            by_title.setdefault(t, []).append(e)
            by_name_school.setdefault((n, sc), []).append(e)

        matched, unmatched = {}, []
        for r in rows:
            t, n, sc = _norm(r.get('Idea Name')), _norm(r.get('Student Name')), _norm(r.get('School'))
            cand = (by_title_name.get((t, n)) or
                    (by_title.get(t) if len(by_title.get(t, [])) == 1 else None) or
                    (by_name_school.get((n, sc)) if len(by_name_school.get((n, sc), [])) == 1 else None))
            if cand and len(cand) == 1:
                matched[cand[0].id] = r
            else:
                unmatched.append((r.get('Rank'), r.get('Idea Name'), r.get('Student Name'), r.get('School'),
                                  'ambiguous' if cand else 'not found in Top 400'))

        self.stdout.write(f'sheet rows={len(rows)} matched={len(matched)} unmatched={len(unmatched)}')
        for u in unmatched:
            self.stdout.write(self.style.WARNING(f'  UNMATCHED rank {u[0]}: {u[1]!s:.40} | {u[2]} | {u[3]} ({u[4]})'))
        if dry_run:
            self.stdout.write('Dry run — nothing changed.')
            return
        if unmatched:
            raise CommandError('Some rows did not match — fix the sheet (or match them manually) and re-run. Nothing changed.')
        with transaction.atomic():
            AIEvaluation.objects.filter(is_top_100=True).exclude(id__in=matched).update(is_top_100=False)
            AIEvaluation.objects.filter(id__in=matched).update(is_top_100=True)
        self.stdout.write(self.style.SUCCESS(f'Top 100 list set: {len(matched)} ideas marked is_top_100. Not released, no emails sent.'))
