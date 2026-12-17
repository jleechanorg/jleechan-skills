from unittest import TestCase
from mairon_release_select import decide

OLD='1'*40
NEW='2'*40

class Debounce(TestCase):
    def test_older_event_and_missed_merge_select_only_current_main(self):
        for pulse in (('push',OLD),('repair',None)):
            self.assertEqual(decide('ios', NEW, pulse, deployment_enabled=True), ('prepare',NEW))

    def test_single_flight_preparation_may_be_superseded_but_no_old_apply(self):
        self.assertEqual(decide('mac', NEW, ('push',NEW), active=(OLD,'preparing'),deployment_enabled=True), ('supersede_preparation',NEW))
        self.assertEqual(decide('mac', NEW, ('push',NEW), active=(NEW,'preparing'),deployment_enabled=True), ('wait',NEW))

    def test_apple_reservation_or_ambiguous_submission_blocks_new_upload(self):
        for state in ('reserved','submitted','uncertain'):
            self.assertEqual(decide('ios', NEW, ('push',NEW),active=(OLD,state),deployment_enabled=True), ('reconcile',OLD))

    def test_existing_install_or_upload_prevents_repeat_for_that_target(self):
        self.assertEqual(decide('ios',NEW,('repair',None),delivered=NEW,deployment_enabled=True), ('already_done',NEW))
        self.assertEqual(decide('iphone',NEW,('repair',None),delivered=OLD,deployment_enabled=True), ('await_device_authority', NEW))
        self.assertEqual(decide('mac',NEW,('repair',None),delivered=OLD,deployment_enabled=True), ('prepare',NEW))

    def test_automatic_execution_defaults_to_disabled_and_does_not_clear_holds(self):
        self.assertEqual(decide('ios',NEW,('push',NEW)), ('disabled',NEW))
        self.assertEqual(decide('ios',NEW,('push',NEW),active=(OLD,'uncertain')), ('reconcile',OLD))

    def test_unrecognized_evidence_is_a_hold_not_a_retry(self):
        self.assertEqual(decide('ios',NEW,('repair',None),active=(OLD,'unknown'),deployment_enabled=True), ('hold',NEW))
        self.assertEqual(decide('mac',NEW,('forged',NEW),deployment_enabled=True), ('hold',NEW))
        self.assertEqual(decide('mac','wrong',('repair',None),deployment_enabled=True), ('hold','wrong'))

    def test_malformed_json_fields_hold_instead_of_throwing(self):
        for value in ([], {}, 1, True, None):
            with self.subTest(field='target', value=value):
                self.assertEqual(decide(value, NEW, ('repair', None)), ('hold', NEW))
            with self.subTest(field='active state', value=value):
                self.assertEqual(decide('ios', NEW, ('push', NEW), active=(OLD, value),
                                        deployment_enabled=True), ('hold', NEW))
            with self.subTest(field='event', value=value):
                self.assertEqual(decide('ios', NEW, (value, NEW)), ('hold', NEW))
            if value is not None:
                with self.subTest(field='repair SHA', value=value):
                    self.assertEqual(decide('ios', NEW, ('repair', value),
                                            deployment_enabled=True), ('hold', NEW))
