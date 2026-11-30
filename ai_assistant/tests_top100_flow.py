"""Top 400 freeze + resubmission re-evaluation + AI-only Top 100 release."""
from datetime import timedelta
from unittest.mock import patch, MagicMock

from django.contrib.auth.models import User
from django.test import TestCase, Client, override_settings
from django.utils import timezone

from accounts.models import UserProfile
from admins.models import ResultsRelease, MilestoneEmailLog
from ai_assistant.evaluator import (evaluate_idea, update_rankings, top100_candidates,
                                    pending_resubmit_reevaluations)
from ai_assistant.models import AIEvaluation
from ai_assistant.tests import FAKE_EVAL_RESPONSE, FAKE_COHERENCE_RESPONSE
from students.models import IdeaSubmission
from students.tests import make_student, SAMPLE_ANSWERS

PARAMS = ['uniqueness_score', 'ease_of_implementation_score', 'feasibility_score', 'impactful_score',
          'sustainable_score', 'conceptual_clarity_score', 'empathy_score', 'creativity_score',
          'communication_score', 'flexible_thinking_score']
_n = [0]


def make_eval(score_each=5, top400=True, rank=None, **flags):
    _n[0] += 1
    s = make_student(f'u{_n[0]}')
    s.is_paid = True
    s.has_seen_welcome_popup = True
    s.has_seen_deadline_extended_popup = True
    s.save()
    sub = IdeaSubmission.objects.create(student=s, status='evaluated', title=f'Idea {_n[0]}',
                                        submitted_at=timezone.now() - timedelta(minutes=10_000 - _n[0]),
                                        **SAMPLE_ANSWERS)
    ev = AIEvaluation.objects.create(submission=sub, is_top_400=top400, rank=rank,
                                     **{p: score_each for p in PARAMS}, **flags)
    ev.refresh_from_db()
    return ev


def mock_ai(MockClient):
    m = MagicMock()
    m.generate_completion.side_effect = [FAKE_EVAL_RESPONSE, FAKE_COHERENCE_RESPONSE]
    MockClient.return_value = m


class ResubmitReevaluationTest(TestCase):
    @patch('ai_assistant.evaluator.OpenRouterClient')
    def test_resubmission_uses_fresh_scores_not_min(self, MockClient):
        ev = make_eval(score_each=3)
        mock_ai(MockClient)
        new = evaluate_idea(ev.submission, force_reevaluate=True, use_new_scores=True)
        self.assertEqual(new.uniqueness_score, 7)        # improved idea scores higher
        self.assertEqual(new.impactful_score, 8)

    @patch('ai_assistant.evaluator.OpenRouterClient')
    def test_plain_force_reevaluate_still_takes_min(self, MockClient):
        ev = make_eval(score_each=3)
        mock_ai(MockClient)
        new = evaluate_idea(ev.submission, force_reevaluate=True)
        self.assertEqual(new.uniqueness_score, 3)

    @patch('ai_assistant.evaluator.OpenRouterClient')
    def test_flags_survive_reevaluation_without_resending_emails(self, MockClient):
        ev = make_eval(is_top_100=True, is_top_12=True, zonal_pitch_invited=True)
        mock_ai(MockClient)
        with patch('students.milestone_emails.send_milestone_email') as send:
            new = evaluate_idea(ev.submission, force_reevaluate=True, use_new_scores=True)
        new.refresh_from_db()
        self.assertEqual((new.is_top_400, new.is_top_100, new.is_top_12, new.zonal_pitch_invited),
                         (True, True, True, True))
        self.assertEqual(send.call_count, 0)
        self.assertEqual(AIEvaluation.objects.filter(submission=ev.submission).count(), 1)

    @patch('ai_assistant.evaluator.OpenRouterClient')
    def test_api_failure_keeps_old_evaluation_and_top400(self, MockClient):
        ev = make_eval(score_each=6)
        m = MagicMock()
        m.generate_completion.side_effect = Exception('OpenRouter 402 no credits')
        MockClient.return_value = m
        with self.assertRaises(Exception):
            evaluate_idea(ev.submission, force_reevaluate=True, use_new_scores=True)
        still = AIEvaluation.objects.get(submission=ev.submission)
        self.assertEqual((still.id, still.is_top_400, still.uniqueness_score), (ev.id, True, 6))

    def test_pending_reevaluation_detection(self):
        ev = make_eval()
        self.assertEqual(pending_resubmit_reevaluations().count(), 0)
        IdeaSubmission.objects.filter(id=ev.submission_id).update(resubmitted_at=timezone.now() + timedelta(seconds=5))
        self.assertEqual(pending_resubmit_reevaluations().count(), 1)
        AIEvaluation.objects.filter(id=ev.id).update(evaluated_at=timezone.now() + timedelta(minutes=1))
        self.assertEqual(pending_resubmit_reevaluations().count(), 0)

    def test_non_top400_resubmission_never_pending(self):
        ev = make_eval(top400=False)
        IdeaSubmission.objects.filter(id=ev.submission_id).update(resubmitted_at=timezone.now() + timedelta(seconds=5))
        self.assertEqual(pending_resubmit_reevaluations().count(), 0)


class Top400FreezeTest(TestCase):
    def test_before_release_membership_recomputed(self):
        ev = make_eval(top400=False)
        update_rankings()
        ev.refresh_from_db()
        self.assertTrue(ev.is_top_400)            # < 400 ideas → everyone in

    def test_after_release_membership_frozen(self):
        inside = make_eval(score_each=1, top400=True)
        outside = make_eval(score_each=10, top400=False)
        dq = make_eval(score_each=0, top400=True, is_disqualified=True)
        ResultsRelease.objects.create(is_published=True)
        update_rankings()
        for e in (inside, outside, dq):
            e.refresh_from_db()
        self.assertTrue(inside.is_top_400)        # low score, still announced
        self.assertFalse(outside.is_top_400)      # high score, but not announced → not added
        self.assertTrue(dq.is_top_400)            # announced, stays (rank cleared)
        self.assertIsNone(dq.rank)
        self.assertEqual(outside.rank, 1)         # ranks still recomputed


FAST_HASH = ['django.contrib.auth.hashers.MD5PasswordHasher']


@override_settings(TOP100_RELEASE_ENABLED=True, RESUBMIT_OPEN=False, PASSWORD_HASHERS=FAST_HASH,
                   IDEA_SUBMISSION_DEADLINE='2000-01-01T00:00:00')
class Top100ReleaseTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        with override_settings(PASSWORD_HASHERS=FAST_HASH):
            admin = User.objects.create_superuser('boss', 'boss@x.com', 'pw')
            UserProfile.objects.get_or_create(user=admin, defaults={'role': 'superadmin'})
            cls.rel = ResultsRelease.objects.create(is_published=True)
            # 110 Top 400 ideas (score_each 1..10 repeated) + 1 outsider with the best score
            cls.evs = [make_eval(score_each=(i % 10) + 1) for i in range(110)]
            cls.outsider = make_eval(score_each=10, top400=False)

    def setUp(self):
        self.c = Client()
        self.c.login(username='boss', password='pw')
        self.rel.refresh_from_db()

    def publish(self):
        with patch('students.milestone_emails.send_milestone_email') as send:
            r = self.c.post('/super-admin/rankings/release-top100/', {'action': 'publish'})
        return r, send

    def test_release_marks_exactly_best_100_of_top400(self):
        r, send = self.publish()
        marked = set(AIEvaluation.objects.filter(is_top_100=True).values_list('id', flat=True))
        self.assertEqual(len(marked), 100)
        self.assertNotIn(self.outsider.id, marked)
        lowest_in = min(AIEvaluation.objects.filter(id__in=marked).values_list('final_score', flat=True))
        highest_out = max(AIEvaluation.objects.filter(is_top_400=True).exclude(id__in=marked)
                          .values_list('final_score', flat=True))
        self.assertGreaterEqual(lowest_in, highest_out)
        self.assertTrue(ResultsRelease.top100_live())
        kinds = [c.args[1] for c in send.call_args_list]
        self.assertEqual(kinds.count('top100'), 100)

    def test_tie_at_cutoff_is_deterministic(self):
        AIEvaluation.objects.filter(is_top_400=True).update(**{p: 5 for p in PARAMS})
        for e in AIEvaluation.objects.filter(is_top_400=True):
            e.save()   # recompute final_score
        first = [e.id for e in top100_candidates()]
        second = [e.id for e in top100_candidates()]
        self.assertEqual(first, second)
        self.assertEqual(len(first), 100)

    @override_settings(TOP100_RELEASE_ENABLED=False)
    def test_blocked_when_locked(self):
        r, send = self.publish()
        self.assertEqual(AIEvaluation.objects.filter(is_top_100=True).count(), 0)
        self.assertEqual(send.call_count, 0)
        self.assertFalse(ResultsRelease.top100_live())

    def test_blocked_before_top400_release(self):
        self.rel.is_published = False
        self.rel.save()
        r, send = self.publish()
        self.assertEqual(AIEvaluation.objects.filter(is_top_100=True).count(), 0)

    @override_settings(RESUBMIT_OPEN=True, RESUBMIT_DEADLINE='2099-01-01T00:00:00')
    def test_blocked_while_resubmit_window_open(self):
        r, send = self.publish()
        self.assertEqual(AIEvaluation.objects.filter(is_top_100=True).count(), 0)

    def test_blocked_while_reevaluation_pending(self):
        IdeaSubmission.objects.filter(id=self.evs[0].submission_id).update(
            resubmitted_at=timezone.now() + timedelta(seconds=5))
        r, send = self.publish()
        self.assertEqual(AIEvaluation.objects.filter(is_top_100=True).count(), 0)
        self.assertEqual(send.call_count, 0)

    def test_unpublish_hides_and_republish_recomputes(self):
        self.publish()
        self.c.post('/super-admin/rankings/release-top100/', {'action': 'unpublish'})
        self.assertFalse(ResultsRelease.top100_live())
        r, send = self.publish()
        self.assertEqual(AIEvaluation.objects.filter(is_top_100=True).count(), 100)

    def test_rankings_page_shows_card(self):
        page = self.c.get('/super-admin/rankings/').content.decode()
        self.assertIn('Release Top 100', page)

    def test_dashboard_badges(self):
        winner = max(self.evs, key=lambda e: e.final_score)
        c = Client()
        c.login(username=winner.submission.student.user.username, password='testpass123')
        lit = lambda html, label, color: f'color:{color};">{label}</p>' in html
        html = c.get('/dashboard/').content.decode()
        self.assertTrue(lit(html, 'Innovator', '#dc2626'))
        self.assertFalse(lit(html, 'Problem Solver', '#16a34a'))   # before Top 100 release
        self.publish()
        html = c.get('/dashboard/').content.decode()
        self.assertTrue(lit(html, 'Problem Solver', '#16a34a'))

    def test_innovator_follows_frozen_flag_not_rank(self):
        e = self.evs[0]
        AIEvaluation.objects.filter(id=e.id).update(rank=450)
        c = Client()
        c.login(username=e.submission.student.user.username, password='testpass123')
        html = c.get('/dashboard/').content.decode()
        self.assertIn('color:#dc2626;">Innovator</p>', html)

    def test_top100_certificate_recipients_follow_release(self):
        from admins.views import _certificate_recipients
        self.assertEqual(_certificate_recipients('top100'), [])
        self.publish()
        self.assertEqual(len(_certificate_recipients('top100')), 100)


@override_settings(TOP100_RELEASE_ENABLED=True)
class BatchReevalEndpointTest(TestCase):
    def test_resubmitted_mode_with_nothing_pending(self):
        admin = User.objects.create_superuser('boss2', 'b2@x.com', 'pw')
        UserProfile.objects.get_or_create(user=admin, defaults={'role': 'superadmin'})
        c = Client()
        c.login(username='boss2', password='pw')
        r = c.post('/super-admin/rankings/batch-evaluate-async/', {'mode': 'resubmitted'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('resubmitted', r.json()['error'])
