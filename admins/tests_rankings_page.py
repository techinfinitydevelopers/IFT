"""Rankings page: correct jury score / team name, and query count independent of idea count."""
from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, Client, override_settings
from django.test.utils import CaptureQueriesContext

from accounts.models import UserProfile
from admins.models import EvaluatorAssignment
from ai_assistant.models import AIEvaluation
from students.models import IdeaSubmission, Team, TeamMembership
from students.tests import make_student, SAMPLE_ANSWERS

FAST_HASH = ['django.contrib.auth.hashers.MD5PasswordHasher']
PLAIN_STATIC = {'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}}


@override_settings(PASSWORD_HASHERS=FAST_HASH, STORAGES=PLAIN_STATIC)
class RankingsPageTest(TestCase):
    def setUp(self):
        admin = User.objects.create_superuser('boss', 'boss@x.com', 'pw')
        UserProfile.objects.get_or_create(user=admin, defaults={'role': 'superadmin'})
        self.jury = User.objects.create_user('jury', 'j@x.com', 'pw')
        self.c = Client()
        self.c.login(username='boss', password='pw')
        self.n = 0

    def add(self, top400=True, team=None, jury_score=None, shortlisted=False):
        self.n += 1
        s = make_student(f's{self.n}')
        sub = IdeaSubmission.objects.create(student=s, status='evaluated', title=f'Idea {self.n}', **SAMPLE_ANSWERS)
        AIEvaluation.objects.create(submission=sub, is_top_400=top400, rank=self.n if top400 else None)
        if team:
            t = Team.objects.create(name=team, team_code=f'T{self.n}', leader=s.user)
            TeamMembership.objects.create(team=t, student=s, role='leader')
        if jury_score is not None:
            EvaluatorAssignment.objects.create(evaluator=self.jury, submission=sub, status='evaluated',
                                               score=jury_score, is_shortlisted=shortlisted)
        return sub

    def test_rows_show_team_and_jury_score(self):
        a = self.add(team='Rockets', jury_score=88, shortlisted=True)
        b = self.add()
        c = self.add(top400=False, team='Owls', jury_score=40)
        ctx = self.c.get('/super-admin/rankings/').context
        top = {r['id']: r for r in ctx['top_400_evaluations']}
        normal = {r['id']: r for r in ctx['normal_evaluations']}
        self.assertEqual((top[a.id]['name'], top[a.id]['evaluator_score'], top[a.id]['is_shortlisted']),
                         ('Rockets', 88, True))
        self.assertEqual((top[b.id]['name'], top[b.id]['evaluator_score'], top[b.id]['is_shortlisted']),
                         ('Test User', None, False))
        self.assertEqual((normal[c.id]['name'], normal[c.id]['evaluator_score']), ('Owls', 40))
        self.assertEqual((ctx['top_400_count'], ctx['normal_count']), (2, 1))

    def test_query_count_does_not_grow_with_ideas(self):
        for _ in range(3):
            self.add(team=None, jury_score=50)
        self.c.get('/super-admin/rankings/')   # warm-up (session / one-time lookups)
        with CaptureQueriesContext(connection) as small:
            self.c.get('/super-admin/rankings/')
        for i in range(20):
            self.add(top400=bool(i % 2), team=f'Team{i}', jury_score=60)
        with CaptureQueriesContext(connection) as big:
            self.c.get('/super-admin/rankings/')
        self.assertEqual(len(small), len(big))
