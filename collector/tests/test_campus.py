"""Which campus an entity is on, and what one server may see of the Email Config tab. All names are invented."""
import unittest

from netmon import campus, cctv_mail

CAMPUSES = [["Code", "Name"], ["AAA", "North"], [" bbb ", "South"], ["AAA", "Again"], ["", "No code"]]
NAMES = {"AAA": "North", "BBB": "South"}
ROWS = [["Institute Name", "Campus", "Monitor", "Emails", "IT SPOC"],
        ["Lab", "AAA", "Yes", "On", "lab@somaiya.edu"], ["Hall", "bbb", "Yes", "On", "hall@somaiya.edu"],
        ["Gym", "", "Yes", "On", "gym@somaiya.edu"], ["Shed", "ZZZ", "Yes", "On", "not-an-address"],
        ["Attic", "", "No", "On", "attic@somaiya.edu"]]


class CampusesTab(unittest.TestCase):
    def test_list_names_and_mistakes(self):
        names, problems = campus.parse_campuses(CAMPUSES)
        self.assertEqual(names, NAMES)
        self.assertEqual([p["row"] for p in problems], [4, 5])
        self.assertEqual({p["tab"] for p in problems}, {"Campuses"})
        self.assertEqual(set(problems[0]), {"tab", "row", "issue", "text"})

    def test_no_code_header(self):
        for rows in ([], [["Campus", "Name"], ["AAA", "North"]]):
            names, problems = campus.parse_campuses(rows)
            self.assertEqual((names, len(problems)), ({}, 1), rows)

    def test_blank_rows_column_order_and_a_missing_name(self):
        names, problems = campus.parse_campuses([[], ["Name", "Code"], ["North", "AAA"], [], ["", "BBB"]])
        self.assertEqual((names, problems), ({"AAA": "North", "BBB": "BBB"}, []))

    def test_a_code_no_server_could_be_given_is_a_mistake(self):
        """config.toml refuses such a code, so its entities would be checked by nobody without a word."""
        names, problems = campus.parse_campuses([["Code", "Name"], ["A A", "North"], ["BBB", "South"]])
        self.assertEqual((names, [(p["row"], p["text"]) for p in problems]), ({"BBB": "South"}, [(2, "A A")]))


class Assign(unittest.TestCase):
    def test_assign_and_limit(self):
        ec = cctv_mail.parse_email_config(ROWS)
        self.assertTrue(ec["campusColumn"])
        assigned, problems = campus.assign(ec, NAMES)
        self.assertEqual(assigned, {"Lab": "AAA", "Hall": "BBB"})
        self.assertEqual([(p["row"], p["issue"]) for p in problems],
                         [(4, "Gym has no Campus, so no server checks it"),
                          (5, "Shed has a Campus that is not in the Campuses tab, so no server checks it")])
        self.assertEqual({p["tab"] for p in problems}, {"Email Config"})
        mine = campus.limit(ec, assigned, ["BBB"])
        self.assertEqual((list(mine["sites"]), mine["modes"], mine["monitor"]), (["Hall"], {"Hall": "on"}, ["Hall"]))
        self.assertEqual(mine["campus"], {"Hall": "BBB"})
        self.assertEqual(mine["problems"], [], "Shed's bad address is not this server's problem")
        self.assertEqual(sorted(ec["sites"]), ["Attic", "Gym", "Hall", "Lab", "Shed"], "the input is not changed")

    def test_two_servers_cover_every_entity_once(self):
        ec = cctv_mail.parse_email_config(ROWS)
        assigned, _ = campus.assign(ec, NAMES)
        a, b = (campus.limit(ec, assigned, [c])["monitor"] for c in ("AAA", "BBB"))
        self.assertEqual((set(a) & set(b), set(a) | set(b)), (set(), set(assigned)))

    def test_limit_keeps_problems_of_no_entity_and_the_recording_hours_served(self):
        rows = [["Emails", "On"], ["Institute Name", "Campus", "Emails", "Recording hours"],
                ["Lab", "AAA", "Maybe", "Mon-Sat 10:00-17:00"], ["Hall", "BBB", "On", "09:00-13:00"]]
        ec = cctv_mail.parse_email_config(rows)
        assigned, _ = campus.assign(ec, NAMES)
        lab, hall = (campus.limit(ec, assigned, [c]) for c in ("AAA", "BBB"))
        self.assertEqual((list(lab["recordingHours"]), list(hall["recordingHours"])), (["Lab"], ["Hall"]))
        self.assertEqual(([p["row"] for p in lab["problems"]], [p["row"] for p in hall["problems"]]), ([1, 3], [1]))

    def test_sheet_without_the_column(self):
        ec = cctv_mail.parse_email_config([["Institute Name", "IT SPOC"], ["Lab", "lab@somaiya.edu"]])
        self.assertEqual((ec["campusColumn"], ec["campus"]), (False, {"Lab": ""}))
        ec = cctv_mail.parse_email_config(None)
        self.assertEqual((ec["campusColumn"], ec["campus"]), (False, {}))

    def test_only_the_exact_header_is_the_campus_column(self):
        ec = cctv_mail.parse_email_config([["Institute Name", " CAMPUS ", "Campus SPOC", "SVV IT SPOC"],
                                           ["Lab", "aaa", "a@somaiya.edu", "b@somaiya.edu"]])
        self.assertEqual((ec["campusColumn"], ec["campus"], ec["problems"]), (True, {"Lab": "AAA"}, []))
        self.assertEqual((ec["sites"]["Lab"]["to"], ec["sites"]["Lab"]["cc"]), (["a@somaiya.edu"], ["b@somaiya.edu"]))
        ec = cctv_mail.parse_email_config([["Institute Name", "Campus SPOC"], ["Lab", "a@somaiya.edu"]])
        self.assertFalse(ec["campusColumn"])

    def test_problems_of_one_entity_name_it(self):
        rows = [["Institute Name", "Campus", "IT SPOC"], ["Lab", "AAA", "bad"], ["Lab", "BBB", "x@somaiya.edu"]]
        ec = cctv_mail.parse_email_config(rows, monitored=["Lab"])
        self.assertEqual([p.get("entity") for p in ec["problems"]], ["Lab", "Lab", "Lab"])
        self.assertEqual(ec["campus"], {"Lab": "AAA"}, "listed twice: the first row counts, on every server")
        old = cctv_mail.parse_email_config([["Emails", "On"], ["Institute Name"]])
        self.assertNotIn("entity", old["problems"][0])


if __name__ == "__main__":
    unittest.main()
