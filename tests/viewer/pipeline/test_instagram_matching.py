"""Two Instagram exports of the same account must not add messages twice."""

import itertools
from pathlib import Path
from random import Random

import pytest

from tests.helpers.instagram_exports import Chat, Msg, make_export
from tests.viewer.instagram_archive import Archive
from viewer.contacts.merger import ContactMerger
from viewer.contacts.service import ContactService

ME = "Sam Example"
OLD, NEW = "instagram-sam-20230101", "instagram-sam-20240401"


@pytest.fixture
def archive(tmp_path) -> Archive:
    return Archive(tmp_path / "viewer")


def import_in_orders(tmp_path, *exports):
    """Import (name, chats, owner?) in every order; return one archive for each."""
    archives = []
    for number, order in enumerate(itertools.permutations(range(len(exports)))):
        archive = Archive(tmp_path / f"order{number}")
        paths = [make_export(archive.root, *export) for export in exports]
        for index in order:
            log = archive.run(paths[index])
            assert (log.status.value, log.messages_failed) == ("completed", 0)
        archive.check()

        before = (archive.messages(True), archive.conversations())
        for path in paths:
            assert archive.run(path).messages_added == 0
        archive.run(*paths)
        assert (archive.messages(True), archive.conversations()) == before
        archives.append(archive)

    first = archives[0]
    for other in archives[1:]:
        assert other.messages(True) == first.messages(True)
        assert other.conversations() == first.conversations()
    return archives


# The rows of the table: what changed between the two exports


def test_renamed_person_and_folder(tmp_path):
    """Both sides of a renamed conversation: 1,190 and 1,183 messages."""

    def chat(folder, name):
        return Chat(
            folder,
            name,
            [
                Msg(name, "2022-05-01 10:00", "Hello"),
                Msg(ME, "2022-05-01 10:01", "Hi!"),
            ],
        )

    new = chat("alexandrar_1234567890", "Alexandra R")
    new.messages.append(Msg("Alexandra R", "2024-02-01 09:00", "New here"))
    for archive in import_in_orders(
        tmp_path, (OLD, [chat("alexrivera_1234567890", "Alex Rivera")]), (NEW, [new])
    ):
        assert archive.messages() == [
            ("2022-05-01 10:00", "Alexandra R", "Hello", None),
            ("2022-05-01 10:01", "Me", "Hi!", None),
            ("2024-02-01 09:00", "Alexandra R", "New here", None),
        ]
        assert archive.conversations() == [("1234567890", "Alexandra R", 3)]
        # One person, who has both names
        assert archive.one("SELECT COUNT(*) FROM contacts WHERE is_me = 0") == 1
        assert archive.contact("alex rivera") == archive.contact("alexandra r")


@pytest.mark.parametrize("has_file", [OLD, NEW])
def test_file_in_only_one_export(tmp_path, has_file):
    """Same folder, same sender, but one export lacks the file: 114 messages."""

    def chat(name):
        photo = {"photos": ["p1.jpg"]} if name == has_file else {"file_missing": True}
        return [
            Chat("alex_1234567890", "Alex", [Msg("Alex", "2022-05-01 10:00", **photo)])
        ]

    for archive in import_in_orders(tmp_path, (OLD, chat(OLD)), (NEW, chat(NEW))):
        assert archive.messages() == [("2022-05-01 10:00", "Alex", None, "p1.jpg")]


def test_file_named_by_both_exports_but_only_in_one(tmp_path, archive):
    chats = [
        Chat(
            "alex_1234567890",
            "Alex",
            [Msg("Alex", "2022-05-01 10:00", photos=["p1.jpg"])],
        )
    ]
    old = make_export(archive.root, OLD, chats)
    new = make_export(archive.root, NEW, chats)
    next(old.rglob("p1.jpg")).unlink()
    archive.run(old)
    assert archive.one("SELECT is_missing FROM attachments") == 1
    archive.run(new)
    assert [
        tuple(r)
        for r in archive.query("SELECT is_missing, source_path FROM attachments")
    ] == [(0, str(next(new.rglob("p1.jpg"))))]


def test_person_deleted_their_account(tmp_path):
    """The sender became "Instagram User": 97 messages, and 30 the other way."""
    old = Chat(
        "alex_1234567890",
        "Alex",
        [Msg("Alex", "2022-05-01 10:00", "Hello", reactions=[("❤", "Alex", None)])],
    )
    new = Chat(
        "instagramuser_1234567890",
        "Instagram User",
        [
            Msg(
                "Instagram User",
                "2022-05-01 10:00",
                "Hello",
                reactions=[("❤", "Instagram User", None)],
            )
        ],
    )
    for exports in ([(OLD, [old]), (NEW, [new])], [(OLD, [new]), (NEW, [old])]):
        for archive in import_in_orders(tmp_path / exports[0][1][0].title, *exports):
            assert archive.messages(True) == [
                ("2022-05-01 10:00", "Alex", "Hello", None),
                ("2022-05-01 10:00", "Alex", "emoji:❤", None),
            ]
            assert archive.one("SELECT COUNT(*) FROM contacts WHERE is_me = 0") == 1


def group(folder, title, people, *messages, **values):
    return Chat(folder, title, list(messages), participants=people, **values)


def test_group_member_renamed(tmp_path):
    """Same folder, but the name of a sender changed: 81 messages."""

    def chat(cleo):
        return group(
            "trip_1234567890",
            "Trip",
            f"Ben, {cleo} and {ME}",
            Msg("Ben", "2022-05-01 10:00", "ok"),
            Msg(cleo, "2022-05-01 10:00", "ok"),
            Msg(cleo, "2022-05-01 10:01", "See you"),
            Msg(cleo, "2022-05-01 10:02", "there"),
            Msg(ME, "2022-05-01 10:03", "Yes"),
        )

    for archive in import_in_orders(
        tmp_path, (OLD, [chat("Cleo")]), (NEW, [chat("Cleopatra")])
    ):
        assert len(archive.messages()) == 5
        assert archive.contact("cleo") == archive.contact("cleopatra")
        assert archive.contact("cleo") != archive.contact("ben")


def test_owner_not_recognized_in_one_export(tmp_path):
    """is_from_me was true in one export and false in the other: 8 messages."""

    def chat(me):
        return [
            Chat(
                "alex_1234567890",
                "Alex",
                [
                    Msg("Alex", "2022-05-01 10:00", "Hello"),
                    Msg(me, "2022-05-01 10:01", "Hi"),
                    Msg(me, "2022-05-01 10:02", "How are you?"),
                ],
            )
        ]

    for archive in import_in_orders(
        tmp_path,
        (OLD, chat("Sam Example")),
        # This one still says who the owner was, not who they are
        (NEW, chat("Sam New"), ("other.name", None)),
    ):
        assert [m[1] for m in archive.messages()] == ["Alex", "Me", "Me"]
        assert archive.conversations() == [("1234567890", "Alex", 3)]


# Conversations


def test_group_renamed_and_moved_from_requests(tmp_path):
    message = Msg("Ben", "2022-05-01 10:00", "Hello")
    people = f"Ben, Cleo and {ME}"
    for archive in import_in_orders(
        tmp_path,
        (
            OLD,
            [group("trip_1234567890", "Trip", people, message, box="message_requests")],
        ),
        (NEW, [group("beach_1234567890", "Beach", people, message)]),
    ):
        assert archive.conversations() == [("1234567890", "Beach", 1)]


@pytest.mark.parametrize(
    "first, second",
    [
        ("Alex", "Bobby"),  # No number at all
        ("alex_2004", "bobby_2004"),  # Usernames that end in a year
        ("alex_19990412", "bobby_19990412"),  # Or a date
        ("alex_aB3dE6gH9k", "bobby_aB3dE6gH9k"),  # Not purely a number
    ],
)
def test_folders_without_thread_number_stay_apart(archive, first, second):
    archive.run(
        make_export(
            archive.root,
            OLD,
            [
                Chat(first, "Alex", [Msg("Alex", "2022-05-01 10:00", "Hello")]),
                Chat(second, "Bobby", [Msg("Bobby", "2022-05-01 10:00", "Hello")]),
            ],
        )
    )
    assert [c[0] for c in archive.conversations()] == sorted([first, second])


def test_username_with_digits_and_thread_number(tmp_path):
    message = Msg("Alex", "2022-05-01 10:00", "Hello")
    for archive in import_in_orders(
        tmp_path,
        (OLD, [Chat("alex_2004_1234567890", "Alex", [message])]),
        (NEW, [Chat("alex_1234567890", "Alex", [message])]),
    ):
        assert archive.conversations() == [("1234567890", "Alex", 1)]


# Messages that look alike but are different


def test_same_text_from_two_people_in_a_minute(tmp_path):
    def chat(*senders):
        return [
            group(
                "trip_1234567890",
                "Trip",
                f"Ben, Cleo and {ME}",
                *(Msg(s, "2022-05-01 10:00", "ok") for s in senders),
            )
        ]

    # Each export lacks the message of someone, for example because it was unsent
    for one, two in (
        (["Ben", "Cleo"], ["Cleo"]),
        (["Ben"], ["Cleo"]),
        (["Ben", "Ben"], ["Cleo", "Ben"]),
    ):
        for archive in import_in_orders(
            tmp_path / "".join(one + two), (OLD, chat(*one)), (NEW, chat(*two))
        ):
            expected = sorted(
                {"Ben": max(one.count("Ben"), two.count("Ben")), "Cleo": 1}.items()
            )
            assert [m[1] for m in archive.messages()] == [
                name for name, count in expected for _ in range(count)
            ]


def test_unclear_group_members_stay_apart(tmp_path):
    """Two people have new names, and nothing says who is who."""

    def chat(*names):
        return [
            group(
                "trip_1234567890",
                "Trip",
                f"{names[0]}, {names[1]} and {ME}",
                *(Msg(name, "2022-05-01 10:00", "ok") for name in names),
            )
        ]

    for archive in import_in_orders(
        tmp_path, (OLD, chat("Ben", "Cleo")), (NEW, chat("Dora", "Emil"))
    ):
        assert len(archive.messages()) == 4
        assert len({archive.contact(n) for n in ("ben", "cleo", "dora", "emil")}) == 4


def test_repeated_texts_in_a_minute(tmp_path):
    def chat(name, count):
        return [
            Chat(
                f"{name}_1234567890",
                name,
                [Msg(name, "2022-05-01 10:00", "ha")] * count,
            )
        ]

    for archive in import_in_orders(
        tmp_path, (OLD, chat("Alex", 2)), (NEW, chat("Alexa", 3))
    ):
        assert len(archive.messages()) == 3


def test_several_photos_in_a_minute(tmp_path):
    at = "2022-05-01 10:00"

    def chat(name, *photos):
        return [
            Chat(
                f"{name}_1234567890",
                name,
                [
                    Msg(name, at, photos=[p]) if p else Msg(name, at, file_missing=True)
                    for p in photos
                ],
            )
        ]

    for archive in import_in_orders(
        tmp_path,
        (OLD, chat("Alex", "p1.jpg", "p2.jpg", "p3.jpg")),
        ("instagram-sam-20230601", chat("Alex", "p2.jpg", None, None)),
        (NEW, chat("Alexa", None, None, None, "p4.jpg")),
    ):
        assert [m[3] for m in archive.messages()] == [
            "p1.jpg",
            "p2.jpg",
            "p3.jpg",
            "p4.jpg",
        ]


def test_same_caption_with_other_photo(tmp_path):
    def chat(*photos):
        return [
            Chat(
                "alex_1234567890",
                "Alex",
                [Msg("Alex", "2022-05-01 10:00", "Look", photos=[p]) for p in photos],
            )
        ]

    for archive in import_in_orders(
        tmp_path, (OLD, chat("p1.jpg")), (NEW, chat("p2.jpg"))
    ):
        assert [m[3] for m in archive.messages()] == ["p1.jpg", "p2.jpg"]


def test_shared_posts(tmp_path):
    """A post can be gone from the newer export; two posts are two messages."""
    at, post = "2022-05-01 10:00", "https://www.instagram.com/{}/?x={}"

    def chat(*links):
        return [
            Chat(
                "alex_1234567890",
                "Alex",
                [Msg("Alex", at, link=link) for link in links],
            )
        ]

    for archive in import_in_orders(
        tmp_path,
        (OLD, chat(post.format("p/AAA", 1), post.format("p/BBB", 1))),
        (NEW, chat(post.format("reel/AAA", 2), None)),
    ):
        assert len(archive.messages()) == 2
        assert (
            archive.one("SELECT COUNT(*) FROM messages WHERE raw_metadata LIKE '%BBB%'")
            == 1
        )
        assert (
            archive.one("SELECT COUNT(*) FROM messages WHERE message_type = 'share'")
            == 2
        )


def test_link_of_a_shared_post_changed(tmp_path):
    """One post on each side is the same one, but two are unclear."""
    at, post = "2022-05-01 10:00", "https://www.instagram.com/{}/"

    def chat(*posts):
        return [
            Chat(
                "alex_1234567890",
                "Alex",
                [Msg(who, at, link=post.format(name)) for who, name in posts],
            )
        ]

    for number, (old, new, expected) in enumerate(
        [
            ([("Alex", "p/AAA")], [("Alex", "p/BBB")], 1),
            (
                [("Alex", "p/AAA"), ("Alex", "p/C")],
                [("Alex", "p/B"), ("Alex", "p/C")],
                2,
            ),
            ([("Alex", "p/AAA"), (ME, "p/C")], [("Alex", "p/B"), (ME, "p/D")], 2),
            ([("Alex", "p/AAA")], [(ME, "p/BBB"), ("Alex", "p/AAA")], 2),
            ([("Alex", "p/A"), ("Alex", "p/B")], [("Alex", "p/C"), ("Alex", "p/D")], 4),
        ]
    ):
        for archive in import_in_orders(
            tmp_path / str(number), (OLD, chat(*old)), (NEW, chat(*new))
        ):
            assert len(archive.messages()) == expected


def test_reactions(tmp_path):
    def chat(name, *more, time="2022-05-02 08:00"):
        return [
            Chat(
                f"{name}_1234567890",
                name,
                [
                    Msg(
                        ME,
                        "2022-05-01 10:00",
                        "One",
                        reactions=[("❤", name, time), *more],
                    ),
                    Msg(ME, "2022-05-01 10:00", "Two", reactions=[("❤", name, time)]),
                ],
            )
        ]

    for archive in import_in_orders(
        tmp_path,
        (OLD, chat("Alex", time=None)),  # Older exports don't say when
        (NEW, chat("Alexa", ("😂", ME, "2024-01-01 08:00"))),
    ):
        assert archive.messages(True) == [
            ("2022-05-01 10:00", "Me", "One", None),
            ("2022-05-01 10:00", "Me", "Two", None),
            ("2022-05-02 08:00", "Alexa", "emoji:❤", None),
            ("2022-05-02 08:00", "Alexa", "emoji:❤", None),
            ("2024-01-01 08:00", "Me", "emoji:😂", None),
        ]
        inline = archive.one(
            "SELECT json_array_length(raw_metadata, '$.inline_reactions') FROM messages"
            " WHERE text = 'One'"
        )
        assert inline == 2


# Several accounts


def test_accounts_that_share_a_group(tmp_path):
    def chat(thread):
        return [
            group(
                f"trip_{thread}",
                "Trip",
                "Ben, Sam Example and Sam Work",
                Msg("Ben", "2022-05-01 10:00", "Hello"),
                Msg("Sam Example", "2022-05-01 10:01", "Hi"),
            )
        ]

    work = ("sam.work", "Sam Work")
    # The same number in both accounts: one conversation
    for archive in import_in_orders(
        tmp_path / "same",
        (OLD, chat("1234567890")),
        ("instagram-work-20240401", chat("1234567890"), work),
    ):
        assert archive.conversations() == [("1234567890", "Trip", 2)]
        assert [m[1] for m in archive.messages()] == ["Ben", "Me"]


def test_accounts_with_other_numbers_keep_received_messages_once(archive):
    """As before: received group messages count once, whatever the number is."""

    def chat(thread):
        return [
            group(
                f"trip_{thread}",
                "Trip",
                "Ben, Sam Example and Sam Work",
                Msg("Ben", "2022-05-01 10:00", "Hello"),
            )
        ]

    archive.run(make_export(archive.root, OLD, chat("1234567890")))
    archive.run(
        make_export(
            archive.root,
            "instagram-work-20240401",
            chat("9876543210"),
            ("sam.work", "Sam Work"),
        )
    )
    assert archive.one("SELECT COUNT(*) FROM messages") == 1
    assert len(archive.conversations()) == 2


def test_chat_between_own_accounts_stays_two_conversations(archive):
    """As before: each account has its own view, with the other one on the left."""

    def chat(folder, title):
        return [
            Chat(
                folder,
                title,
                [
                    Msg("Sam Example", "2022-05-01 10:00", "Hello"),
                    Msg("Sam Work", "2022-05-01 10:01", "Hi"),
                ],
            )
        ]

    one = make_export(archive.root, OLD, chat("samwork_1234567890", "Sam Work"))
    two = make_export(
        archive.root,
        "instagram-work-20240401",
        chat("samexample_1234567890", "Sam Example"),
        ("sam.work", "Sam Work"),
    )
    for paths in ([one], [two], [one, two]):
        archive.run(*paths)
    assert [c[2] for c in archive.conversations()] == [2, 2]
    assert archive.one("SELECT SUM(is_from_me) FROM messages") == 2


def test_two_groups_of_one_account_with_the_same_message(tmp_path):
    """Not a message that another account got too: this account has both groups."""
    at = "2023-12-31 23:59"
    trip = group(
        "trip_1234567890",
        "Trip",
        f"Ben, Cleo and {ME}",
        Msg("Ben", at, "Happy new year"),
    )
    work = group(
        "work_9876543210",
        "Work",
        f"Ben, Dora and {ME}",
        Msg("Ben", at, "Happy new year"),
    )
    for archive in import_in_orders(tmp_path, (OLD, [trip]), (NEW, [trip, work])):
        assert len(archive.messages()) == 2


# Contacts


def two_exports(archive):
    def chat(name):
        return [
            Chat(f"{name}_1234567890", name, [Msg(name, "2022-05-01 10:00", "Hello")])
        ]

    return (
        make_export(archive.root, OLD, chat("Alex")),
        make_export(archive.root, NEW, chat("Alexa")),
    )


def test_name_chosen_by_user_stays(archive):
    old, new = two_exports(archive)
    archive.run(old)
    contact = archive.contact("alex")
    ContactService().update_display_name(contact, "My Friend")
    archive.run(new)
    assert archive.contact("alexa") == contact
    assert archive.conversations() == [("1234567890", "My Friend", 1)]


def test_contacts_split_by_user_stay_apart(archive):
    old, new = two_exports(archive)
    archive.run(old)
    archive.run(new)
    contact = archive.contact("alex")
    identity = archive.one(
        "SELECT id FROM contact_identities WHERE identity_value = 'alex'"
    )
    split = ContactMerger().unmerge(contact, identity)
    for export in (old, new, old):
        assert archive.run(export).messages_added == 0
    assert archive.contact("alex") == split
    assert archive.contact("alexa") == contact


def test_contacts_merged_by_user_stay_merged(archive):
    old, new = two_exports(archive)
    archive.change(
        "INSERT INTO contacts (id, display_name, display_name_source) VALUES ('c', 'Lex', 'user')"
    )
    archive.run(old)
    ContactMerger().merge(archive.contact("alex"), "c")
    archive.run(new)
    assert archive.contact("alex") == archive.contact("alexa") == "c"
    assert archive.conversations()[0][1] == "Lex"


def test_new_name_that_already_has_a_contact(tmp_path):
    """The new name was first seen in a group, which the export lists earlier."""
    trip = "Trip", f"Ben, Alexa and {ME}"
    hello = Msg("Alexa", "2024-02-01 10:00", "Hello all")
    for archive in import_in_orders(
        tmp_path,
        (
            OLD,
            [Chat("x_1234567890", "Alex", [Msg("Alex", "2022-05-01 10:00", "Hello")])],
        ),
        (
            NEW,
            [
                group("atrip_9876543210", *trip, hello),
                Chat(
                    "x_1234567890", "Alexa", [Msg("Alexa", "2022-05-01 10:00", "Hello")]
                ),
            ],
        ),
    ):
        assert archive.contact("alex") == archive.contact("alexa")
        assert (
            archive.one(
                "SELECT COUNT(*) FROM merge_history WHERE triggered_by = 'user'"
            )
            == 0
        )


def test_fixture_export_twice(archive):
    """The committed fixture, which follows the documented format."""
    from tests.fixtures.export_tree import copy_export_fixture

    export = archive.root / "instagram" / "instagram-testuser-20240115"
    Path(export).mkdir(parents=True)
    copy_export_fixture("instagram_messages", "current_format_doc_html", export)
    assert archive.run(export).messages_added == 3
    assert archive.run(export).messages_added == 0


def test_full_reimport(archive):
    old, new = two_exports(archive)
    archive.run(old)
    archive.run(old, new, full_reimport=True)
    assert archive.conversations() == [("1234567890", "Alexa", 1)]
    archive.check()


@pytest.mark.parametrize("seed", range(8))
def test_random_chats_in_every_order(tmp_path, seed):
    """Three exports of the same chats, in which names, folders and files change."""
    random = Random(seed)
    # (person, minute, text or None for a photo), often alike and close together
    sent = {
        thread: [
            (
                random.randrange(people),
                random.randrange(40),
                random.choice(["ok", "ha", None, f"text {n}"]),
            )
            for n in range(60)
        ]
        for thread, people in (("1111111111", 2), ("2222222222", 4))
    }
    exports = []
    for number, date in enumerate(("20220801", "20230801", "20240801")):
        chats = []
        for thread, messages in sent.items():
            # The owner is person 0. Only one other person changes their name
            names = [ME, "Ana" if number < 1 else "Anna", "Ben", "Cleo"]
            chats.append(
                Chat(
                    f"{'old' if number < 2 else 'new'}_{thread}",
                    "Trip" if thread[0] == "2" else names[1],
                    [
                        (
                            Msg(names[person], f"2022-05-01 10:{minute:02}", text)
                            if text
                            else Msg(
                                names[person],
                                f"2022-05-01 10:{minute:02}",
                                photos=[f"{thread}_{n}.jpg"],
                            )
                        )
                        for n, (person, minute, text) in enumerate(messages)
                    ],
                    participants=(
                        f"{names[1]}, Ben, Cleo and {ME}" if thread[0] == "2" else None
                    ),
                )
            )
        exports.append((f"instagram-sam-{date}", chats))
    for archive in import_in_orders(tmp_path, *exports):
        # Nothing is lost, and nothing is there twice
        assert len(archive.messages()) == 120


def test_database_of_an_older_version(archive):
    """Messages with old IDs would be added again. A full import replaces them."""
    chats = [
        Chat(
            "instagramuser_2222222222",
            "Instagram User",
            [Msg("Instagram User", "2022-05-02 10:00", "Goodbye")],
        )
    ]
    path = make_export(archive.root, OLD, chats)
    archive.run(path)
    # As older versions had it: named after the folder, also in the contact
    archive.change(
        "UPDATE conversations SET platform_id = 'instagramuser_2222222222'"
        " WHERE platform = 'instagram'"
    )
    archive.change(
        "UPDATE contact_identities SET identity_value = ? WHERE identity_value = ?",
        "deleted_user:instagramuser_2222222222",
        "deleted_user:2222222222",
    )
    gone = archive.contact("deleted_user:instagramuser_2222222222")
    ContactService().update_display_name(gone, "Old Friend")

    log = archive.run(path)
    assert log.messages_added == 0
    assert "delete the existing messages first" in log.error_message

    log = archive.run(path, full_reimport=True)
    assert (log.messages_added, log.error_message) == (1, None)
    assert archive.contact("deleted_user:2222222222") == gone
    assert ("2222222222", "Old Friend", 1) in archive.conversations()
    archive.check()
