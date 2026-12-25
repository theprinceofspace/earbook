# Earbook

Your audiobooks and ebooks on your own server. Browse your library, download books, send ebooks to a Kindle,
and listen to every audiobook in your favorite podcast app through your own private feed.

Free and open source. Runs in Docker.

## Install

```sh
mkdir earbook && cd earbook
curl -L https://github.com/theprinceofspace/earbook/archive/refs/heads/master.tar.gz | tar xz --strip-components=1
cp .env.example .env     # then set your two book folders
docker compose up -d --build
```

Open `http://<your-server>:5555`. The first visit asks you to create the admin account. That's it.

Earbook only reads your book folders. It never changes or deletes your files.

## Adding people

In Settings, People, make an **invite link** and text or email it. The person picks their own username and
password, and their feed is ready right away. You choose how long the link works (1 to 30 days) and how many
people can use it (1 to 10), and you can cancel an open invite at any time. You can also add someone yourself
and give them a password.

## Podcast feed

Everyone you add gets their own sign-in and their own private feed link (Settings, or the Home page).
Paste it into Apple Podcasts, Overcast, Pocket Casts or any podcast app. If a link ever gets out,
make a new one in Settings and the old one stops working.

**Listening away from home** needs Earbook to be reachable from the internet, the same as any self-hosted app:
forward the port on your router, or put it behind your own domain with a reverse proxy (Synology has one built in).
If you use a domain, enter it as the **Public address** in Settings so feed links use it.
HTTPS is recommended when Earbook is on the open internet, so passwords and feed links travel encrypted.

## Covers

Earbook uses art embedded in each file first, then an image in the book's folder (`cover.jpg`, `folder.jpg` and similar),
then looks up the title on [Open Library](https://openlibrary.org). Books with no cover anywhere get a generated title cover.
Admins can replace any cover from the book's details. Online lookups can be turned off in Settings.

## Send to Kindle

In Settings, enter an email account you own (Gmail and iCloud need an app password). Then each person adds that
address to their approved senders at [amazon.com/myk](https://www.amazon.com/myk) and saves their Kindle address once.

## Moving from an older Earbook

Keep your `data` folder and use the same folders. Your library and feed episodes carry over.
If your old setup used `RSS_PASSWORD`, add `EARBOOK_PASSWORD=<that password>` to `.env` and existing podcast
subscriptions keep working while you switch everyone to personal feed links.

## How this was built

I wrote the first version of Earbook by hand about six years ago: a minimal prototype that ran on my MacBook and served my audiobooks as a podcast feed. It worked for me, but it wasn't something anyone else could install.

For this public release I rebuilt it with heavy help from Claude, an AI assistant. I decided what it should do and how it should behave, and Claude wrote most of the new code. It comes with 32 automated tests that run on every change. I run it every day on my own Synology NAS, and that install is where new versions get tried first.

The full breakdown is in [ai-declaration.md](ai-declaration.md).

If something breaks or doesn't make sense, please [open an issue](https://github.com/theprinceofspace/earbook/issues). I read them all.

## License

MIT
