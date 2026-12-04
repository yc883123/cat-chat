import unittest

from naiba.crew.handoffs import validate_handoff


class CrewHandoffTests(unittest.TestCase):
    def setUp(self):
        self.members = {name: {'reports_to': manager} for name, manager in (
            ('lead', 'user'), ('other', 'user'), ('writer', 'lead'), ('editor', 'lead'), ('video', 'other'))}

    def check(self, action, sender, targets, *, kind='handoff', source='message-id'):
        validate_handoff(kind, sender, targets, self.members, {'action': action}, source)

    def test_assignment_and_delivery_follow_direct_reports(self):
        self.check('assign', 'lead', ['writer', 'editor'])
        self.check('deliver', 'editor', ['lead'])
        for action in ('accept', 'return'):
            self.check(action, 'lead', ['editor'], kind='review')

    def test_no_peer_or_cross_team_assignments_and_reviews(self):
        for action, sender, targets, kind in [
            ('assign', 'writer', ['editor'], 'handoff'), ('assign', 'lead', ['video'], 'handoff'),
            ('deliver', 'editor', ['other'], 'handoff'), ('deliver', 'writer', ['lead', 'other'], 'handoff'),
            ('accept', 'other', ['editor'], 'review'), ('return', 'lead', ['other'], 'review'),
            ('assign', 'user', ['writer'], 'handoff'), ('assign', 'lead', ['missing'], 'handoff')]:
            with self.subTest(action=action, sender=sender, targets=targets), self.assertRaises(ValueError):
                self.check(action, sender, targets, kind=kind)

    def test_invalid_event_shape_rejected(self):
        for action, targets, source in [('approve', ['editor'], 'm'), ('assign', [], 'm'),
                                        ('assign', ['writer', 'writer'], 'm'), ('assign', ['writer'], '')]:
            with self.subTest(action=action, targets=targets, source=source), self.assertRaises(ValueError):
                self.check(action, 'lead', targets, source=source)
