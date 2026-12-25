# Changelog

## 1.1.2

- Invite links: in Settings, People, make a link that lets someone create their own account. Choose how long it works (1 to 30 days) and how many people can use it (1 to 10), and cancel open invites any time
- Settings now always shows the address to add to your Kindle's approved senders
- Download history in Settings, People now shows whether each book was an audiobook or an ebook

## 1.1.1

- Container is now named just "earbook"
- Default port is now 5555. Choose another with EARBOOK_PORT in .env, so updates never undo it
- The old shared-password feed no longer puts anyone's personal feed key in its episode links
- Better default description for the podcast feed, and a Description field in Settings, General to write your own

## 1.1.0

- See who's using Earbook: Settings, People shows each person's last activity, and how many places and books they downloaded from in the past week
- Full download history for each person, for admins; everyone sees their own recent downloads
- Sharing limits: a feed link used from more than 10 places in a day pauses itself, and each person can download up to 20 different books a day (both adjustable, 0 turns them off)
- Admins can pause and unpause any feed; a new feed link turns a paused one back on
- Feeds and pages ask podcast directories and search engines to leave them out
- Warns when a feed link only works on your home network, and how to fix it
- Copy buttons work on plain http pages
- Google Books' daily limit no longer stalls lookups: Earbook pauses Google, keeps going with Open Library, and retries missing books later
- Titles with subtitles are looked up by their main title, so more covers and descriptions are found
- Optional Google Books API key in Settings
- Quieter log

## 1.0.0

First public release.

- Library of audiobooks and ebooks with search, sorting and book details
- A private podcast feed for each person, in any podcast app
- First-run setup and a Settings page; an admin plus any number of people
- Covers from the files, the book's folder, Open Library or Google Books, with generated title covers as a fallback
- Missing descriptions filled in from Google Books or Open Library
- Send to Kindle through your own email account
- Audio is sent with the type that matches each file's contents, with streaming support
- Light and dark mode, phone-friendly layout
- Rescans only read new or changed files
