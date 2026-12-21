# Earbook

Your audiobooks and ebooks on your own server, with a private podcast feed so you can listen in any podcast app.

> Work in progress. Setup in the browser, user accounts and per-person feed links are coming next.

## Quick start (Docker)

```sh
cp .env.example .env    # then edit it: your book folders and a password
docker compose up -d --build
```

Open `http://<your-server>:5566` and sign in.

## Podcast feed

The feed lives at `/podcast.xml`. Podcast apps sign in with any username and your Earbook password.
Audio is served with the right file type for what each file really is, and supports streaming.

If people reach Earbook from outside your home through a domain, set `PUBLIC_URL` in `.env` so feed links use it.

## Send to Kindle (optional)

Fill in the email settings in `.env` with your own email account (Gmail and iCloud need an app password),
then add that address to your approved senders at amazon.com/myk.

## License

MIT
