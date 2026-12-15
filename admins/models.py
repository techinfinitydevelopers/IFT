from django.db import models
from django.contrib.auth.models import User
from students.models import IdeaSubmission, Student, School


class JuryAssignment(models.Model):
    """Legacy jury assignment — kept for backward compat"""
    submission = models.ForeignKey(IdeaSubmission, on_delete=models.CASCADE, related_name='jury_assignments')
    jury_name = models.CharField(max_length=200)
    jury_org = models.CharField(max_length=200, blank=True, help_text="Organisation / Institution")
    assigned_on = models.DateField(null=True, blank=True)
    evaluated_on = models.DateField(null=True, blank=True)
    jury_score = models.IntegerField(null=True, blank=True, help_text="Score given by jury (0-100)")
    notes = models.TextField(blank=True)

    def __str__(self):
        return f"{self.jury_name} → {self.submission}"

    class Meta:
        ordering = ['-assigned_on']


class EvaluatorAssignment(models.Model):
    """Evaluator assigned to manually review a submission (Top 400)"""
    STATUS_CHOICES = [
        ('assigned', 'Assigned'),
        ('in_progress', 'In Progress'),
        ('evaluated', 'Evaluated'),
    ]

    evaluator = models.ForeignKey(User, on_delete=models.CASCADE, related_name='evaluator_assignments')
    submission = models.ForeignKey(IdeaSubmission, on_delete=models.CASCADE, related_name='evaluator_assignments')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='assigned')
    assigned_on = models.DateTimeField(auto_now_add=True)
    evaluated_on = models.DateTimeField(null=True, blank=True)
    score = models.IntegerField(null=True, blank=True, help_text="Manual evaluation score (0-100)")
    parameter_scores = models.JSONField(default=dict, blank=True, help_text="Dict of parameter: score")
    is_shortlisted = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    def __str__(self):
        return f"{self.evaluator.get_full_name()} → {self.submission}"

    class Meta:
        ordering = ['-assigned_on']
        unique_together = ['evaluator', 'submission']


class Content(models.Model):
    """Content management for Announcements, FAQs and Training sessions"""
    TYPE_CHOICES = [
        ('announcement', 'Announcement'),
        ('faq', 'FAQ'),
        ('training', 'Upcoming Training Calendar'),
    ]
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('published', 'Published'),
        ('scheduled', 'Scheduled'),
        ('archived', 'Archived'),
    ]
    VISIBILITY_CHOICES = [
        ('all', 'All Users'),
        ('students', 'Students Only'),
        ('evaluators', 'Evaluators Only'),
        ('schools', 'Schools Only'),
        ('admins', 'Admins Only'),
        ('top100', 'Top 100 Students Only'),
        ('top400', 'Top 400 Students Only'),
    ]

    content_type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    title = models.CharField(max_length=300)
    subtitle = models.CharField(max_length=300, blank=True)
    body = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    visibility = models.CharField(max_length=20, choices=VISIBILITY_CHOICES, default='all')
    tags = models.CharField(max_length=500, blank=True)
    author = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='contents')
    scheduled_at = models.DateTimeField(null=True, blank=True)
    # Set once the "2 days before scheduled_at" reminder notification / "on scheduled_at" go-live
    # notification has fired, so the daily cron never double-sends either one.
    reminder_notification_sent = models.BooleanField(default=False)
    live_notification_sent = models.BooleanField(default=False)
    # When ticked (on a published announcement), this is the one shown in the
    # "Upcoming Idea Booster Masterclass" widget on the student dashboard.
    is_idea_booster_masterclass = models.BooleanField(default=False)
    # Training-calendar specific fields
    event_date = models.DateField(null=True, blank=True)
    event_time = models.CharField(max_length=50, blank=True)
    event_mode = models.CharField(max_length=50, blank=True, default='Online')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"[{self.get_content_type_display()}] {self.title}"

    class Meta:
        ordering = ['-created_at']


class Phase(models.Model):
    """Competition phase/timeline management"""
    STATUS_CHOICES = [
        ('upcoming', 'Upcoming'),
        ('active', 'Active'),
        ('completed', 'Completed'),
    ]

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='upcoming')
    order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name} ({self.get_status_display()})"

    @property
    def days_remaining(self):
        from django.utils import timezone
        if self.status == 'completed':
            return 0
        delta = (self.end_date - timezone.now().date()).days
        return max(0, delta)

    class Meta:
        ordering = ['order', 'start_date']


class CertificateIssue(models.Model):
    """Audit record of a certificate emailed to a student (or school).

    One row per send attempt. The batch sender skips students who already have a
    successful row for the same cert_type (unless the admin forces a resend).
    """
    CERT_TYPE_CHOICES = [
        ('participation', 'Participation (Idea Submission)'),
        ('top100', 'Top 100'),
        ('top400', 'Top 400'),
        ('school_champion', 'School Champion'),
    ]
    STATUS_CHOICES = [
        ('sent', 'Sent'),
        ('failed', 'Failed'),
    ]

    student = models.ForeignKey(
        Student, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='certificates'
    )
    school = models.ForeignKey(
        School, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='certificates'
    )
    cert_type = models.CharField(max_length=30, choices=CERT_TYPE_CHOICES)
    recipient_email = models.EmailField()
    name_used = models.CharField(max_length=300)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='sent')
    error = models.TextField(blank=True)
    is_test = models.BooleanField(default=False)
    sent_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='certificates_sent'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"[{self.get_cert_type_display()}] {self.name_used} <{self.recipient_email}> ({self.status})"

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['cert_type', 'status']),
            models.Index(fields=['student', 'cert_type']),
        ]


class MilestoneEmailLog(models.Model):
    """Dedup record for automated milestone/journey emails (Top 400, Top 100,
    Top 12, School Winner, Zonal Pitch invite, submission/resubmit reminders).

    One row per (student, milestone) — the sender checks this first so the
    same email is never sent twice, even if the trigger runs repeatedly
    (ranking recompute, daily cron, etc).
    """
    MILESTONE_CHOICES = [
        ('idea_reminder', 'Idea Submission Reminder'),
        ('idea_published', 'Idea Published'),
        ('top400', 'Top 400 Announcement'),
        ('resubmit_reminder', 'Resubmit Reminder'),
        ('school_winner', 'School Winner Announcement'),
        ('top100', 'Top 100 Announcement'),
        ('zonal_pitch', 'Zonal Pitch Fest Invite'),
        ('top12', 'Top 12 Announcement'),
        ('hall_of_fame', 'Hall of Fame / Pitch Ticket'),
    ]

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name='milestone_emails'
    )
    milestone = models.CharField(max_length=30, choices=MILESTONE_CHOICES)
    sent_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"[{self.get_milestone_display()}] {self.student}"

    class Meta:
        ordering = ['-sent_at']
        unique_together = ['student', 'milestone']


class RecurringEmailLog(models.Model):
    """Dedup record for weekly/recurring school-facing broadcasts (e.g. the
    Teacher Mentorship Session reminder, sent every Wednesday). Keyed by
    (school, email_key, sent_date) so the SAME day never double-sends (e.g. if
    the cron runs twice), but the next occurrence (next Wednesday) sends fine
    since the date differs.
    """
    school = models.ForeignKey(
        School, on_delete=models.CASCADE, related_name='recurring_emails'
    )
    email_key = models.CharField(max_length=50)
    sent_date = models.DateField()

    def __str__(self):
        return f"[{self.email_key}] {self.school} ({self.sent_date})"

    class Meta:
        ordering = ['-sent_date']
        unique_together = ['school', 'email_key', 'sent_date']


class HallOfFameEntry(models.Model):
    photo = models.ImageField(upload_to='halloffame/', blank=True, null=True, help_text="Student/team photo (optional)")
    student_name = models.CharField(max_length=300)
    school_name = models.CharField(max_length=300)
    idea_title = models.CharField(max_length=300)
    idea_description = models.TextField(blank=True, help_text="Short description shown on card")
    problem_statement = models.TextField(blank=True)
    proposed_solution = models.TextField(blank=True)
    tags = models.JSONField(default=list, help_text="List of SDG tag strings e.g. ['SDG 11 - Sustainable Cities']")
    rank = models.PositiveIntegerField(help_text="1-24")
    season = models.CharField(max_length=50, default='Season 5', help_text="e.g. Season 5")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['rank']

    def __str__(self):
        return f"#{self.rank} - {self.student_name} ({self.season})"


class DigitalResource(models.Model):
    """Downloadable marketing collateral (WhatsApp templates, flyers,
    brochures, standees, banners, BMC, pitch templates, etc.) shown to
    Students and/or Schools, uploaded/managed by admins."""

    CATEGORY_CHOICES = [
        ('whatsapp_template', 'WhatsApp Template'),
        ('flyer', 'Flyer'),
        ('brochure', 'Brochure'),
        ('standee', 'Standee'),
        ('banner', 'Banner'),
        ('bmc', 'Business Model Canvas (BMC)'),
        ('pitch_template', 'Pitch Template'),
        ('other', 'Other'),
    ]
    VISIBILITY_CHOICES = [
        ('all', 'Students & Schools'),
        ('students', 'Students Only'),
        ('schools', 'Schools Only'),
    ]

    title = models.CharField(max_length=200)
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES, default='other')
    description = models.CharField(max_length=300, blank=True)
    file = models.FileField(upload_to='digital_resources/%Y/%m/')
    visibility = models.CharField(max_length=20, choices=VISIBILITY_CHOICES, default='all')
    is_active = models.BooleanField(default=True)
    uploaded_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='uploaded_resources')
    created_at = models.DateTimeField(auto_now_add=True)
    # Manual display order on the school Marketing Collaterals page (lower first).
    order = models.IntegerField(default=0)

    class Meta:
        ordering = ['order', '-created_at']

    def __str__(self):
        return f"[{self.get_category_display()}] {self.title}"

    @property
    def file_extension(self):
        name = self.file.name or ''
        return name.rsplit('.', 1)[-1].upper() if '.' in name else ''

    @property
    def is_image(self):
        """True for image files — the school view shows these as a thumbnail."""
        return self.file_extension in ('JPG', 'JPEG', 'PNG', 'WEBP', 'GIF', 'BMP')


class StudentImportBatch(models.Model):
    """One ID-based bulk-import run (no student emails).

    ID-based imports generate a Login ID + password per student and we keep a
    recoverable copy of those credentials here so the admin can re-download the
    exact same sheet later (e.g. a student forgot their password). ONLY the
    ID-based flow writes here — the email-based bulk upload is untouched and
    never creates a batch.
    """
    client_key = models.CharField(max_length=64, unique=True,
                                  help_text="Frontend-generated id tying all chunks of one upload together")
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name='import_batches')
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='student_import_batches')
    created_at = models.DateTimeField(auto_now_add=True)
    file_name = models.CharField(max_length=255, blank=True)
    student_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.school.name} — {self.student_count} students ({self.created_at:%d %b %Y})"


class ImportBatchCredential(models.Model):
    """One student's login credentials inside an ID-based import batch.

    The password is stored ENCRYPTED (Fernet, key derived from SECRET_KEY) so the
    credential sheet can be re-exported with the exact same password. It is never
    stored in plaintext.
    """
    batch = models.ForeignKey(StudentImportBatch, on_delete=models.CASCADE, related_name='credentials')
    student = models.ForeignKey(Student, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='import_credentials')
    name = models.CharField(max_length=300)
    login_id = models.CharField(max_length=64)
    grade = models.CharField(max_length=10, blank=True)
    password_enc = models.TextField(help_text="Fernet-encrypted password (never plaintext)")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f"{self.login_id} ({self.name})"


class ResultsRelease(models.Model):
    """Singleton switch for the Top 400 / rank 'controlled release'.

    AI evaluation + ranking keep running silently in the backend as students
    submit. While `is_published` is False (the default), NO rank / Top 400 badge
    is shown to students or schools, and NO Top 400 / Top 100 milestone emails
    are sent. On release day the admin flips this on ('Finalize & Release
    Results') — which reveals results everywhere and sends the milestone emails
    once. Only one row is ever used (id=1)."""
    is_published = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='results_releases')
    # Separate, later Top 100 release (AI score within the frozen Top 400).
    top100_published = models.BooleanField(default=False)
    top100_published_at = models.DateTimeField(null=True, blank=True)
    top100_published_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                            related_name='top100_releases')

    class Meta:
        verbose_name = 'Results Release'
        verbose_name_plural = 'Results Release'

    def __str__(self):
        return 'Published' if self.is_published else 'Hidden (silent)'

    @classmethod
    def load(cls):
        """Return the singleton row, creating it (hidden) on first use."""
        obj = cls.objects.first()
        if obj is None:
            obj = cls.objects.create()
        return obj

    @classmethod
    def is_live(cls):
        """True once results have been released to students/schools."""
        obj = cls.objects.first()
        return bool(obj and obj.is_published)

    @classmethod
    def top100_live(cls):
        """True once the Top 100 has been released."""
        obj = cls.objects.first()
        return bool(obj and obj.is_published and obj.top100_published)


class ScoreEditLog(models.Model):
    """Audit trail for manual AI-score edits made by an admin (Edit Score on the
    submission page). Keeps the before/after parameter scores."""
    submission = models.ForeignKey(IdeaSubmission, on_delete=models.CASCADE, related_name='score_edits')
    edited_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    old_scores = models.JSONField(default=dict)
    new_scores = models.JSONField(default=dict)
    old_total = models.IntegerField(null=True, blank=True)
    new_total = models.IntegerField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"SUB-{self.submission_id}: {self.old_total} -> {self.new_total}"
