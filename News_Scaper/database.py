import os
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from typing import TypedDict, cast

import mysql.connector
from dotenv import load_dotenv
from mysql.connector.abstracts import MySQLConnectionAbstract, MySQLCursorAbstract

load_dotenv()

LIKE = 2
DISLIKE = 1


class UserRecord(TypedDict):
    """Represent a user returned by the dispatcher query."""

    id: int
    email: str
    username: str


def connect_database() -> MySQLConnectionAbstract | None:
    """Open a MySQL connection using the configured credentials."""
    try:
        return cast(
            MySQLConnectionAbstract,
            mysql.connector.connect(
                host=os.getenv("DB_host"),
                user=os.getenv("DB_user"),
                password=os.getenv("DB_password"),
                database=os.getenv("DB_database") or os.getenv("DB_NAME"),
            ),
        )
    except mysql.connector.Error as error:
        print(f"Error connecting to the database: {error}")
        return None


@contextmanager
def _database_cursor(
    *, dictionary: bool = False
) -> Iterator[tuple[MySQLConnectionAbstract, MySQLCursorAbstract]]:
    """Open and close the connection and cursor for one database operation."""
    connection = connect_database()
    if connection is None:
        raise mysql.connector.InterfaceError("Database connection unavailable")

    with (
        closing(connection),
        closing(connection.cursor(dictionary=dictionary)) as cursor,
    ):
        yield connection, cursor


def insert_user(name: str, email: str) -> None:
    """Add a user to the database."""
    query = "INSERT INTO users (username, email) VALUES (%s, %s)"
    with _database_cursor() as (connection, cursor):
        cursor.execute(query, (name, email))
        connection.commit()
    print("User inserted successfully")


def insert_keyword(user_id: int, keyword: str, preference: int) -> None:
    """Add a keyword with a valid preference for the given user."""
    if preference not in (DISLIKE, LIKE):
        print("Preference must be 1 or 2")
        return

    query = "INSERT INTO keywords (user_id, keyword, preference) VALUES (%s, %s, %s)"
    with _database_cursor() as (connection, cursor):
        cursor.execute(query, (user_id, keyword, preference))
        connection.commit()
    print("Keyword inserted successfully")


def insert_seen_news(user_id: int, title: str, link: str) -> None:
    """Record an article as seen by the given user."""
    insert_seen_news_batch(user_id, [(title, link)])


def insert_seen_news_batch(
    user_id: int, articles: Iterable[tuple[str, str]]
) -> None:
    """Record all articles in one transaction for the given user."""
    rows = [(user_id, title, link) for title, link in articles]
    if not rows:
        return

    query = "INSERT INTO seen_news (user_id, title, link) VALUES (%s, %s, %s)"
    with _database_cursor() as (connection, cursor):
        connection.start_transaction()
        try:
            cursor.executemany(query, rows)
            connection.commit()
        except mysql.connector.Error:
            connection.rollback()
            raise


def get_keywords(user_id_: int) -> list[tuple[str, int]]:
    """Return all keywords and preferences for the given user."""
    query = "SELECT keyword, preference FROM keywords WHERE user_id = %s"
    with _database_cursor() as (_, cursor):
        cursor.execute(query, (user_id_,))
        return cast(list[tuple[str, int]], cursor.fetchall())


def get_positive_keywords(user_id: int) -> list[str]:
    """Return non-empty keywords that the given user likes."""
    return [
        keyword.strip()
        for keyword, preference in get_keywords(user_id)
        if preference == LIKE and keyword.strip()
    ]


def get_seen_titles(user_id_: int) -> list[str | None]:
    """Return the titles stored in the user's article history."""
    return [title for title, _ in get_seen_articles(user_id_)]


def get_seen_articles(user_id: int) -> list[tuple[str | None, str | None]]:
    """Return saved titles and links for the given user."""
    query = "SELECT title, link FROM seen_news WHERE user_id = %s"
    with _database_cursor() as (_, cursor):
        cursor.execute(query, (user_id,))
        return cast(list[tuple[str | None, str | None]], cursor.fetchall())


def get_all_users() -> list[UserRecord]:
    """Return all users, or an empty list if they could not be loaded."""
    try:
        with _database_cursor(dictionary=True) as (_, cursor):
            cursor.execute("SELECT id, email, username FROM users")
            return cast(list[UserRecord], cursor.fetchall())
    except mysql.connector.Error as error:
        print(f"Error loading users: {error}")
        return []


def get_user_recipient(user_id: int) -> dict[str, str] | None:
    """Return the email and username for a user, if available."""
    query = "SELECT email, username FROM users WHERE id = %s"
    try:
        with _database_cursor(dictionary=True) as (_, cursor):
            cursor.execute(query, (user_id,))
            return cast(dict[str, str] | None, cursor.fetchone())
    except mysql.connector.Error as error:
        print(f"Error loading recipient for user {user_id}: {error}")
        return None
