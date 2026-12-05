import os
import smtplib
from collections.abc import Iterable
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import mysql.connector
from dotenv import load_dotenv

from database import (
    get_all_users,
    get_positive_keywords,
    get_seen_articles,
    get_user_recipient,
    insert_seen_news_batch,
)
from scanner import fetch_headlines, runscaner, unseen_articles

load_dotenv()

SMTP_TIMEOUT = 15


def send_email(user_id: int, news_list: list[tuple[str, str]]) -> bool:
    """Send an article digest to a user and report whether it succeeded."""
    sender_gmail = os.getenv("BOT_sender_gmail")
    sender_password = os.getenv("BOT_sender_password")
    user_data = get_user_recipient(user_id)

    if not user_data:
        print(f"No email recipient available for user {user_id}")
        return False
    receiver_email = user_data["email"]
    user_name = user_data["username"]

    msg = MIMEMultipart()
    msg["From"] = sender_gmail
    msg["To"] = receiver_email
    msg["Subject"] = f"{user_name}, you have {len(news_list)} new articles"

    text_body = "Here are your latest articles\n"
    for title, url in news_list:
        text_body += f"-TITLE: {title}\n"
        text_body += f"LINK: {url}\n"
        text_body += "-" * 40 + "\n"
    text_body += "\nBot v1.0 - Engineering"
    msg.attach(MIMEText(text_body, "plain"))

    accepted = False
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=SMTP_TIMEOUT) as server:
            server.starttls()
            server.login(sender_gmail, sender_password)
            server.send_message(msg)
            accepted = True
    except Exception as error:
        if accepted:
            print(f"Error closing SMTP session after email acceptance: {error}")
        else:
            print(f"Error sending email: {error}")

    return accepted


def mark_news_as_seen(
    user_id: int, news_list: Iterable[tuple[str, str]]
) -> None:
    """Record the articles sent to the given user."""
    insert_seen_news_batch(user_id, news_list)


def run_global_bot() -> None:
    """Fetch headlines and send each user a digest of matching new articles."""
    all_headlines = fetch_headlines()
    if not all_headlines:
        print("No headlines available from BBC News.")
        return

    users = get_all_users()

    for user in users:
        user_id = user["id"]
        user_email = user["email"]
        print(f"--- Processing: {user['username']} ---")

        try:
            history = get_seen_articles(user_id)
        except mysql.connector.Error as error:
            print(f"Could not load article history for {user['username']}: {error}")
            continue

        try:
            positive_keywords = [
                keyword.lower() for keyword in get_positive_keywords(user_id)
            ]
        except mysql.connector.Error as error:
            print(
                f"Could not load positive keywords for {user['username']}: {error}"
            )
            continue

        matches = (
            (title, link)
            for title, link in all_headlines
            if any(keyword in title.lower() for keyword in positive_keywords)
        )
        interesting_for_this_user = unseen_articles(matches, history)

        if interesting_for_this_user:
            print(
                f"Found {len(interesting_for_this_user)} articles for {user_email}"
            )
            if send_email(user_id, interesting_for_this_user):
                try:
                    mark_news_as_seen(user_id, interesting_for_this_user)
                except mysql.connector.Error as error:
                    print(
                        f"Could not save article history for {user['username']}: "
                        f"{error}"
                    )
        else:
            print(f"No new articles for {user['username']}.")
