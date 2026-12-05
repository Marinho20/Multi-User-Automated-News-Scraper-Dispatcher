import importlib
import io
import runpy
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, Mock, call, patch

import mysql.connector
import pytest
import requests


SOURCE = Path(__file__).resolve().parents[1] / "News_Scaper"
ARTICLE = ("New climate report published", "https://www.bbc.com/news/articles/1")
USER = {"id": 7, "username": "Ana", "email": "ana@example.test"}


@pytest.fixture
def modules(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[ModuleType, ModuleType, ModuleType]]:
    """Import fresh application modules with external connections mocked."""
    monkeypatch.syspath_prepend(str(SOURCE))
    for name in ("database", "scanner", "bot"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    try:
        with patch("dotenv.load_dotenv"), patch("mysql.connector.connect"):
            bot = importlib.import_module("bot")
        yield bot, sys.modules["scanner"], sys.modules["database"]
    finally:
        for name in ("bot", "scanner", "database"):
            sys.modules.pop(name, None)


@pytest.fixture
def send_email(
    modules: tuple[ModuleType, ModuleType, ModuleType],
) -> Callable[[int, list[tuple[str, str]]], bool]:
    """Capture the original email sender before the dispatcher replaces it."""
    return modules[0].send_email


@pytest.fixture
def dispatch(
    modules: tuple[ModuleType, ModuleType, ModuleType],
    monkeypatch: pytest.MonkeyPatch,
    send_email: Callable[[int, list[tuple[str, str]]], bool],
) -> ModuleType:
    """Provide a dispatcher with mocked feed, user, history, and email operations."""
    bot, _, database = modules
    monkeypatch.setattr(bot, "fetch_headlines", Mock(return_value=[ARTICLE]))
    monkeypatch.setattr(bot, "get_all_users", Mock(return_value=[USER]))
    monkeypatch.setattr(bot, "get_seen_articles", Mock(return_value=[]))
    monkeypatch.setattr(database, "get_keywords", Mock(return_value=[("CLIMATE", 2)]))
    monkeypatch.setattr(bot, "insert_seen_news_batch", Mock())
    monkeypatch.setattr(bot, "send_email", Mock(return_value=True))
    return bot


@pytest.fixture
def smtp_server(
    dispatch: ModuleType,
    modules: tuple[ModuleType, ModuleType, ModuleType],
    monkeypatch: pytest.MonkeyPatch,
    send_email: Callable[[int, list[tuple[str, str]]], bool],
) -> MagicMock:
    """Simulate an SMTP server and a database recipient lookup."""
    _, _, database = modules
    monkeypatch.setattr(dispatch, "send_email", send_email)
    monkeypatch.setenv("BOT_sender_gmail", "sender@example.test")
    monkeypatch.setenv("BOT_sender_password", "test-password")
    connection = Mock()
    connection.cursor.return_value.fetchone.return_value = USER
    monkeypatch.setattr(database, "connect_database", Mock(return_value=connection))
    smtp = MagicMock()
    smtp.__enter__.return_value = smtp
    monkeypatch.setattr(dispatch.smtplib, "SMTP", Mock(return_value=smtp))
    return smtp


@pytest.mark.parametrize("relative_url", ["/news/articles/1", "news/articles/1"])
def test_scanner_extracts_headline_and_expands_relative_url(
    modules: tuple[ModuleType, ModuleType, ModuleType],
    monkeypatch: pytest.MonkeyPatch,
    relative_url: str,
) -> None:
    """Extract valid headlines and expand relative article URLs."""
    _, scanner, _ = modules
    response = Mock(text=f"""
        <a data-testid="internal-link" href="{relative_url}">New climate report published</a>
        <a data-testid="internal-link" href="/news">Home</a>
        <a data-testid="internal-link">Headline with no link</a>
        <a href="/other">Link without the BBC marker</a>
    """)
    monkeypatch.setattr(scanner.requests, "get", Mock(return_value=response))

    assert scanner.fetch_headlines() == [ARTICLE]
    response.raise_for_status.assert_called_once_with()


@pytest.mark.parametrize(
    "title_html",
    [
        "Climate <strong>report</strong> published",
        "Climate re<strong>port</strong> published",
    ],
)
def test_scanner_preserves_word_boundaries_in_nested_html(
    modules: tuple[ModuleType, ModuleType, ModuleType],
    monkeypatch: pytest.MonkeyPatch,
    title_html: str,
) -> None:
    """Preserve existing spaces and keep words split by markup intact."""
    _, scanner, _ = modules
    response = Mock(
        text=f'<a data-testid="internal-link" href="/news/articles/1">{title_html}</a>'
    )
    monkeypatch.setattr(scanner.requests, "get", Mock(return_value=response))

    assert scanner.fetch_headlines() == [("Climate report published", ARTICLE[1])]


def test_scanner_handles_http_failure(
    modules: tuple[ModuleType, ModuleType, ModuleType],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Return an empty feed when the HTTP response fails."""
    _, scanner, _ = modules
    response = Mock()
    response.raise_for_status.side_effect = requests.HTTPError("503")
    monkeypatch.setattr(scanner.requests, "get", Mock(return_value=response))

    assert scanner.fetch_headlines() == []


def test_dispatch_fetches_once_and_filters_for_each_user(
    dispatch: ModuleType,
    modules: tuple[ModuleType, ModuleType, ModuleType],
) -> None:
    """Fetch the feed once and apply each user's keywords independently."""
    _, _, database = modules
    other_user = {"id": 8, "username": "Rui", "email": "rui@example.test"}
    dispatch.get_all_users.return_value = [USER, other_user]
    database.get_keywords.side_effect = [[("CLIMATE", 2)], [("sports", 2)]]

    dispatch.run_global_bot()

    dispatch.fetch_headlines.assert_called_once_with()
    assert database.get_keywords.call_args_list == [call(7), call(8)]
    dispatch.send_email.assert_called_once_with(7, [ARTICLE])
    dispatch.insert_seen_news_batch.assert_called_once_with(7, [ARTICLE])


def test_dispatch_skips_user_when_history_lookup_fails(
    dispatch: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """Skip a failed history lookup and still deliver to the next user."""
    other_user = {"id": 8, "username": "Rui", "email": "rui@example.test"}
    dispatch.get_all_users.return_value = [USER, other_user]
    dispatch.get_seen_articles.side_effect = [
        mysql.connector.InterfaceError("Connection lost"),
        [],
    ]

    dispatch.run_global_bot()

    assert dispatch.get_seen_articles.call_args_list == [call(7), call(8)]
    dispatch.send_email.assert_called_once_with(8, [ARTICLE])
    dispatch.insert_seen_news_batch.assert_called_once_with(8, [ARTICLE])
    assert "Could not load article history for Ana" in capsys.readouterr().out


@pytest.mark.parametrize(
    "history_row",
    [("Earlier headline", "/news/articles/1#old"), (ARTICLE[0], None)],
)
def test_dispatch_skips_an_article_already_seen(
    dispatch: ModuleType, history_row: tuple[str, str | None]
) -> None:
    """Skip saved URLs and recognize legacy rows with only a title."""
    dispatch.get_seen_articles.return_value = [history_row]

    dispatch.run_global_bot()

    dispatch.send_email.assert_not_called()
    dispatch.insert_seen_news_batch.assert_not_called()


def test_dispatch_continues_when_keyword_query_fails(
    dispatch: ModuleType, modules: tuple[ModuleType, ModuleType, ModuleType]
) -> None:
    """Deliver to the next user when a keyword lookup fails."""
    _, _, database = modules
    dispatch.get_all_users.return_value = [
        USER,
        {"id": 8, "username": "Rui", "email": "rui@example.test"},
    ]
    database.get_keywords.side_effect = [
        mysql.connector.InterfaceError("Keyword lookup failed"),
        [("climate", 2)],
    ]

    dispatch.run_global_bot()

    dispatch.send_email.assert_called_once_with(8, [ARTICLE])
    dispatch.insert_seen_news_batch.assert_called_once_with(8, [ARTICLE])


def test_blank_positive_keywords_do_not_trigger_delivery(
    dispatch: ModuleType, modules: tuple[ModuleType, ModuleType, ModuleType]
) -> None:
    """Ignore empty and whitespace-only positive keywords."""
    _, _, database = modules
    database.get_keywords.return_value = [("", 2), ("  ", 2)]

    dispatch.run_global_bot()

    dispatch.send_email.assert_not_called()
    dispatch.insert_seen_news_batch.assert_not_called()


def test_entry_point_can_run_with_cp1252_stdout(
    dispatch: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run a delivery from the entry point with Windows-encoded output."""
    with io.TextIOWrapper(io.BytesIO(), encoding="cp1252") as output:
        with monkeypatch.context() as context:
            context.setattr(sys, "stdout", output)
            runpy.run_path(str(SOURCE / "main.pyw"), run_name="__main__")

    dispatch.send_email.assert_called_once_with(7, [ARTICLE])


def test_dispatch_skips_users_when_the_feed_is_empty(
    dispatch: ModuleType,
) -> None:
    """Skip user lookups and delivery when the feed is empty."""
    dispatch.fetch_headlines.return_value = []

    dispatch.run_global_bot()

    dispatch.get_all_users.assert_not_called()
    dispatch.send_email.assert_not_called()


def test_dispatch_sends_a_digest_and_records_it(
    dispatch: ModuleType,
    smtp_server: MagicMock,
) -> None:
    """Send the digest to the user's address and record its articles."""
    dispatch.run_global_bot()

    assert dispatch.smtplib.SMTP.call_args.kwargs["timeout"] == 15
    smtp_server.send_message.assert_called_once()
    message = smtp_server.send_message.call_args.args[0]
    assert message["To"] == USER["email"]
    text_part = message.get_payload(0)
    body = text_part.get_payload(decode=True).decode(text_part.get_content_charset())
    assert all(value in body for value in ARTICLE)
    dispatch.insert_seen_news_batch.assert_called_once_with(7, [ARTICLE])


def test_disliked_keyword_does_not_trigger_delivery(
    dispatch: ModuleType,
    modules: tuple[ModuleType, ModuleType, ModuleType],
) -> None:
    """Ignore a headline that matches only a disliked keyword."""
    _, _, database = modules
    database.get_keywords.return_value = [("climate", 1), ("sports", 2)]

    dispatch.run_global_bot()

    dispatch.send_email.assert_not_called()
    dispatch.insert_seen_news_batch.assert_not_called()


def test_smtp_quit_failure_still_marks_accepted_article_as_seen(
    dispatch: ModuleType,
    smtp_server: MagicMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Record an accepted article even if closing the SMTP session fails."""
    smtp_server.__exit__.side_effect = dispatch.smtplib.SMTPResponseException(
        500, b"QUIT failed"
    )

    dispatch.run_global_bot()

    smtp_server.send_message.assert_called_once()
    dispatch.insert_seen_news_batch.assert_called_once_with(7, [ARTICLE])
    assert (
        "Error closing SMTP session after email acceptance"
        in capsys.readouterr().out
    )


def test_smtp_failure_does_not_mark_article_as_seen(
    dispatch: ModuleType,
    smtp_server: MagicMock,
) -> None:
    """Leave articles unseen when SMTP rejects the digest."""
    smtp_server.send_message.side_effect = dispatch.smtplib.SMTPDataError(
        451, b"Try again later"
    )

    dispatch.run_global_bot()

    smtp_server.send_message.assert_called_once()
    dispatch.insert_seen_news_batch.assert_not_called()


def test_duplicate_feed_entries_are_delivered_once(
    dispatch: ModuleType,
) -> None:
    """Include a repeated article only once in the digest."""
    dispatch.fetch_headlines.return_value = [
        ARTICLE,
        (ARTICLE[0], f"{ARTICLE[1]}#summary"),
    ]

    dispatch.run_global_bot()

    dispatch.send_email.assert_called_once_with(7, [ARTICLE])
    dispatch.insert_seen_news_batch.assert_called_once_with(7, [ARTICLE])


def test_a_different_article_with_the_same_title_is_delivered(
    dispatch: ModuleType,
) -> None:
    """Deliver distinct articles even when they share a title."""
    dispatch.get_seen_articles.return_value = [ARTICLE]
    new_article = (ARTICLE[0], "https://www.bbc.com/news/articles/2")
    dispatch.fetch_headlines.return_value = [new_article]

    dispatch.run_global_bot()

    dispatch.send_email.assert_called_once_with(7, [new_article])


def test_single_user_scanner_can_process_a_matching_article(
    modules: tuple[ModuleType, ModuleType, ModuleType],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Return a matching article from the single-user scanner."""
    _, scanner, _ = modules
    monkeypatch.setattr(scanner, "fetch_headlines", Mock(return_value=[ARTICLE]))
    monkeypatch.setattr(scanner, "get_keywords", Mock(return_value=[("climate", 2)]))
    monkeypatch.setattr(scanner, "get_seen_articles", Mock(return_value=[]))
    save = Mock()
    monkeypatch.setattr(scanner, "insert_seen_news", save)

    assert scanner.runscaner(7) == [ARTICLE]
    save.assert_called_once_with(7, *ARTICLE)


@pytest.mark.parametrize("env_key", ["DB_NAME", "DB_database"])
def test_connection_uses_the_configured_database_name(
    modules: tuple[ModuleType, ModuleType, ModuleType],
    env_key: str,
) -> None:
    """Pass the configured database name to the MySQL connector."""
    _, _, database = modules
    with patch.dict("os.environ", {env_key: "configured_db"}, clear=True):
        with patch("mysql.connector.connect") as connect:
            database.connect_database()

    assert connect.call_args.kwargs["database"] == "configured_db"


@pytest.mark.parametrize("fail_batch", [False, True])
def test_seen_news_batch_uses_one_transaction(
    modules: tuple[ModuleType, ModuleType, ModuleType],
    monkeypatch: pytest.MonkeyPatch,
    fail_batch: bool,
) -> None:
    """Commit both articles together or roll back a failed batch."""
    _, _, database = modules
    connection = Mock()
    cursor = connection.cursor.return_value
    monkeypatch.setattr(database, "connect_database", Mock(return_value=connection))
    other_article = ("New climate summit announced", "https://example.test/2")
    articles = [ARTICLE, other_article]

    if fail_batch:
        cursor.executemany.side_effect = mysql.connector.DataError(
            "The second article could not be inserted"
        )
        with pytest.raises(mysql.connector.DataError):
            database.insert_seen_news_batch(7, articles)
        connection.commit.assert_not_called()
        connection.rollback.assert_called_once_with()
    else:
        database.insert_seen_news_batch(7, articles)
        connection.commit.assert_called_once_with()
        connection.rollback.assert_not_called()

    connection.start_transaction.assert_called_once_with()
    cursor.executemany.assert_called_once_with(
        "INSERT INTO seen_news (user_id, title, link) VALUES (%s, %s, %s)",
        [(7, *ARTICLE), (7, *other_article)],
    )
    cursor.close.assert_called_once_with()
    connection.close.assert_called_once_with()


def test_user_query_closes_connection_when_cursor_creation_fails(
    modules: tuple[ModuleType, ModuleType, ModuleType],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Close the connection even when opening the cursor fails."""
    _, _, database = modules
    connection = Mock()
    connection.cursor.side_effect = mysql.connector.InterfaceError("Connection lost")
    monkeypatch.setattr(database, "connect_database", Mock(return_value=connection))

    assert database.get_all_users() == []
    connection.close.assert_called_once_with()


def test_entry_point_handles_an_unavailable_database(
    modules: tuple[ModuleType, ModuleType, ModuleType],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run the entry point when the MySQL server rejects the connection."""
    bot, _, _ = modules
    connect = Mock(side_effect=mysql.connector.InterfaceError("Connection lost"))
    monkeypatch.setattr(mysql.connector, "connect", connect)
    monkeypatch.setattr(bot, "fetch_headlines", Mock(return_value=[ARTICLE]))

    runpy.run_path(str(SOURCE / "main.pyw"), run_name="__main__")

    connect.assert_called_once()


def test_bbc_request_has_a_timeout(
    modules: tuple[ModuleType, ModuleType, ModuleType],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Set an explicit timeout on requests to BBC News."""
    _, scanner, _ = modules
    get = Mock(return_value=Mock(text=""))
    monkeypatch.setattr(scanner.requests, "get", get)

    scanner.fetch_headlines()

    assert get.call_args.kwargs.get("timeout") is not None
