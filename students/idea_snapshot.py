"""Keep the original (pre-resubmit) Top 400 idea forever — see IdeaSnapshot."""

SNAPSHOT_FIELDS = ['title', 'competition_track', 'final_category', 'ai_suggested_category',
                   'q1_target_group', 'q2_exact_problem', 'q3_solution_simple', 'q4_differentiation',
                   'q5_build_steps', 'q6_resources', 'q7_positive_change', 'q8_challenges',
                   'q9_team_fit', 'q10_feedback', 'q11_creative_element', 'q12_pitch',
                   'status', 'submitted_at']
EVAL_FIELDS = ['final_score', 'rank', 'is_top_400', 'uniqueness_score', 'ease_of_implementation_score',
               'feasibility_score', 'impactful_score', 'sustainable_score', 'conceptual_clarity_score',
               'empathy_score', 'creativity_score', 'communication_score', 'flexible_thinking_score',
               'evaluated_at', 'is_disqualified',
               'uniqueness_justification', 'ease_of_implementation_justification', 'feasibility_justification',
               'impactful_justification', 'sustainable_justification', 'conceptual_clarity_justification',
               'empathy_justification', 'creativity_justification', 'communication_justification',
               'flexible_thinking_justification']


def _plain(v):
    if hasattr(v, 'isoformat'):
        return v.isoformat()
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def snapshot_pre_resubmit(submission):
    """Save the current idea as its `pre_resubmit` snapshot — ONCE. Safe to call
    repeatedly: if a snapshot exists (or the idea was already resubmitted, so the
    current content is no longer the original) nothing is overwritten."""
    from students.models import IdeaSnapshot
    if submission is None or submission.pk is None:
        return None
    existing = IdeaSnapshot.objects.filter(submission=submission, kind='pre_resubmit').first()
    if existing or submission.resubmitted_at:
        return existing
    data = {f: _plain(getattr(submission, f, None)) for f in SNAPSHOT_FIELDS if hasattr(submission, f)}
    files = [{'type': u.file_type, 'name': u.original_filename, 'path': u.file.name,
              'size': u.file_size} for u in submission.uploaded_files.all()]
    ev = {}
    try:
        e = submission.ai_evaluation
        ev = {f: _plain(getattr(e, f, None)) for f in EVAL_FIELDS}
    except Exception:
        pass
    snap, _ = IdeaSnapshot.objects.get_or_create(
        submission=submission, kind='pre_resubmit',
        defaults={'data': data, 'files': files, 'ai_evaluation': ev})
    return snap


def snapshot_all_top400():
    """Bulk safety net: snapshot every Top 400 idea not yet resubmitted."""
    from students.models import IdeaSubmission
    n = 0
    for sub in (IdeaSubmission.objects.filter(ai_evaluation__is_top_400=True, resubmitted_at__isnull=True)
                .exclude(snapshots__kind='pre_resubmit').prefetch_related('uploaded_files')
                .select_related('ai_evaluation')):
        if snapshot_pre_resubmit(sub):
            n += 1
    return n
