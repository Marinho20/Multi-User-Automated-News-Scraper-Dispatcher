# Multi-User Automated News Scraper and Dispatcher

This Python application reads BBC News headlines and emails each user a digest
of articles that match their positive keywords. It fetches the headlines once
per run and stores each user's article history in MySQL.

## Setup

You need Python 3.12 or later, a MySQL server, and a Gmail account configured
for SMTP. Run the following commands from the repository root.

### 1. Install the dependencies

```sh
python -m pip install -r requirements.txt
```

### 2. Create the database

Open [SQL TABLES.txt](News_Scaper/SQL%20TABLES.txt) in your MySQL client and
execute the file. The script creates and selects the `news_hunter` database
and creates the `users`, `keywords`, `news`, and `seen_news` tables.

### 3. Configure the application

Create a `.env` file in the repository root and replace the example values with
your own. Keep the file out of version control.

```dotenv
DB_host=localhost
DB_user=your_mysql_user
DB_password=your_mysql_password
DB_NAME=news_hunter
BOT_sender_gmail=your_account@gmail.com
BOT_sender_password=your_gmail_app_password
```

Existing installations can keep using `DB_database`. If both database name
variables are set, `DB_database` takes precedence. The bot connects to Gmail
SMTP on port 587 and uses STARTTLS.

### 4. Add a user and keywords

Run these statements in the same MySQL session. Replace the example email
address with the address that should receive the digest.

```sql
USE news_hunter;

INSERT INTO users (username, email)
VALUES ('Example Reader', 'reader@example.com');

INSERT INTO keywords (user_id, keyword, preference)
VALUES (LAST_INSERT_ID(), 'climate change', 2);
```

Preference `2` marks a positive keyword. The dispatcher uses case-insensitive
substring matching against headlines. A keyword with preference `1` does not
trigger a digest by itself.

## Run the dispatcher

```sh
python News_Scaper/main.pyw
```

Each invocation runs one cycle and exits. For recurring delivery, schedule
this command from the repository root using a system scheduler such as
Windows Task Scheduler.

Within a digest, articles are deduplicated by their normalized URLs. The bot
also checks the user's saved history before sending. It records the digest's
articles in one MySQL transaction after SMTP accepts the email. If that
database write fails, a later run may send those articles again.

## Run the tests

```sh
python -m pip install pytest
python -m pytest -q
```

The test suite simulates BBC News, MySQL, and SMTP. It runs without a live
database or email credentials.
