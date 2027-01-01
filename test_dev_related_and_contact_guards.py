import unittest
from backend.src.facilities.db.ticket_reliability import similar
from backend.src.facilities.db.offline_vendor_intake import SUSPECT

class TestPublicDevGuards(unittest.TestCase):
    def test_related_water_leak_and_expansion(self):
        self.assertTrue(similar("Room 204 ceiling leak", "Room 204 water dripping near doorway."))
        self.assertTrue(similar("Room 204 ceiling leak", "Room 204 ceiling leak. Water dripping near ceiling."))
        self.assertFalse(similar("Room 204 ceiling leak", "Room 204 door latch broken."))
        self.assertFalse(similar("Room 204 gas leak", "Room 204 water dripping near doorway."))
    def test_new_contact_payment_reference_held(self):
        self.assertIsNotNone(SUSPECT.search("Use the new contact and payment reference on this message."))
        self.assertIsNotNone(SUSPECT.search("Please update the contact details."))
        self.assertIsNone(SUSPECT.search("The existing verified contact confirmed the inspection notes."))

if __name__=="__main__":unittest.main()
