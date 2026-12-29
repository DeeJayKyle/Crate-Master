# Changelog

## v3.9.0 — Ready for the gig

- **Build a set** (Crate Studio): choose a crate, a length and how the energy should go. You get an order that mixes in key and tempo, change it by dragging, and save it as a Serato crate.
- **What to play next** always has an answer: when nothing fits, it shows the closest songs and what is off, such as “12 BPM faster, same key”.
- **Test with Serato** (djay Pro link): makes a copy of one song with three cues, and tells you what it means when Serato doesn't show them.
- **Report a problem** (Settings → About & updates): a report you read and change first. Nothing is sent by itself.
- **Shorter titles:** “Boda Boda (Clean)” with a Clean badge is now just “Boda Boda” in the lists. Your files and tags stay as they are.
- **SA Amapiano** is from South Africa. CrateMate no longer asks.
- Covers are remembered between starts, and amber buttons stay readable when you point at them.

## v3.8.0 — New look

- **Covers in your song list**, bigger waveforms and an amber look with far fewer boxes.
- **Shorter, plainer words** on every page. A song is a song everywhere.
- **“Ask your library”** is the new name of the Assistant.
- **One clear line on what leaves your PC** (Settings → Online services and About): song names and tags, never your music.
- The Gemini key is called **Google key**. Yours keeps working.

## v3.7.1 — Quicker sound checks

- **Sound quality** measures several songs at once and remembers each result, so a second run only looks at new songs. The verdicts are the same.
- **Screen readers:** the crate list, the tabs and the bar at the bottom are described correctly, and the page of an open song has a heading.
- “Browse library” is called **Tracks** everywhere.

## v3.7.0 — Safer, clearer, and yours to check first

### Your songs are safer
- **Undoing an import never deletes the only copy of a song.** If the download is gone, the song goes to the trash instead.
- **Clean, Dirty, Intro, Extended and Radio Edit stay apart.** They keep their label in the file name and are never treated as copies of each other. Filter by version in Tracks, or use it in smart crates.
- **An undo that fails stays in History**, so you can try again, or forget it. History keeps far more steps, and says when a file is no longer there to put back.
- **A damaged file is replaced only** when nearly all of it still plays, and the original waits in the trash.
- **Library backup** (Cues & crates → Backups): tags, cues and loops of all songs in one small file, and back again.
- A mistyped library folder is refused instead of created, and 22 kHz songs no longer stop Remove duplicates.

### You decide
- **Previews you can edit:** untick single files in Clean names and Clean up downloads, and choose which copy stays in Remove duplicates.
- **It asks first** before a tool works on your whole library without a preview.
- **Fix tags** can take only the songs without a genre, or only those that weren't settled.
- **Trash:** empty only what is older than 30 days.

### Easier to find your way
- **First steps** for a new library, a drop area on the Autopilot page, and a fix button beside each problem on Home and Health.
- **“Ready to play?”** checks a crate for missing files, BPM, key, cues and low quality.
- **“Check this file”** on the djay page shows which cues are really in a song.
- **Player:** loop a section (L), zoom into the waveform, or make it small so the list has more room.
- **Songs without BPM or key** go into a crate to analyse in Serato, with one click.
- **Song lists:** save as CSV, or copy the missing ones. **Sound quality:** sort, and make a crate of likely fakes.
- Genres & countries has three tabs, Crate Studio a shorter toolbar, and a run without results says what that means.
- The Assistant knows the pages the app has today.

### For everyone
- Stronger contrast, underlined links, headings and crate lists that screen readers understand, and the Tab key stays inside an open window.
- Clean names is much quicker on large libraries.

### Your Gemini key
- **CrateMate no longer comes with a Gemini key.** Anyone could have taken it out of the app. Add your own free one in Settings → Online services; it is checked when you save it. YouTube lookups work without one.
- On Windows the key is stored encrypted for your account.

### Releases
- Everything that goes into the Windows app is pinned and checked before it is built in.

## v3.6.1 — Cues Serato can see

- **Cues in MP3s that Serato hadn't analysed yet** now also go into the older tag Serato reads its first five cues from. Before, only the newer tag was written, and the pads could stay empty.
- **djay Pro link:** **Copy cues** once more completes the files that lack that tag.

## v3.6.0 — Cues from djay Pro, and cues in videos

- **djay Pro link**, beside Crate Studio: copies the cues and loops djay Pro set, saved Magic Cues included, into your files as Serato hot cues, with their names and colours.
- **Finds the right file by its address**, also for songs you played in djay from Serato's own crates. By title, artist and length only when that fails and a single file fits.
- **Your own Serato cues stay**, unless you ask for them to be replaced. A BPM and key are only added where the file has none.
- **djay's playlists and history** become Serato crates under “djay”. Smart playlists don't.
- **Copy new cues by itself** (off at first): follows djay while CrateMate is open and Serato is closed.
- djay's library is only read, never changed. Everything can be undone from History. On the command line: `cratemate --djay`.
- **Cues in M4A, MP4, M4V, MOV, MKV and WebM** as well as MP3 and FLAC, in every feature that writes them.
- **Videos to MP4** (Tools, or `--convert-videos`): Serato can't open MKV and WebM. This makes MP4s of them with their tags, cover and cues, and copies the picture as it is where it can.
- **Auto-Cue and Loudness** now also take the videos in a folder.

## v3.5.0 — Fast cues again, a simpler Autopilot, and undo for anything

### Auto-cue is quick
- **2 to 3 seconds a song** on a 4-core processor without a graphics card. Version 3.4 took over a minute, because it always used its largest models. Those are now a choice: **Exact listening** on the Auto-Cue page.
- **A smaller model finds the bars.** On 14 real songs it found the same ones as the large model, except for a few bars of one song.
- **Serato's BPM helps**, so a song is no longer counted at half or double speed.
- Exact listening is quicker too, by about a quarter on a processor with enough memory.
- The comment only shows the loudness when you measured it with Sound quality & loudness.

### Autopilot does three things
- **Clean names, Tagging and Auto-cue**, nothing else.
- **Every other job has a page of its own:** the new **Tools** section has Clean names, Fix tags, Remove duplicates, Sound quality & loudness, and Rekordbox & Traktor.

### Tags
- **"Other" is no genre.** Songs that say so are looked up again, and CrateMate never writes it.
- **Tagged songs are marked** inside the file and skipped the next time, also after you rename or move them. Library health lists those not tagged yet. Songs tagged by earlier versions are looked up once more to get the mark.

### Undo anything, alone
- **Each step in History has its own Undo**, not only the latest. What you did since stays.
- **One stage of an Autopilot run** can be undone too: only the names, only the tags or only the cues.

## v3.4.0 — Everything heard on your PC, tags in three quick steps

### Cues without the internet
- **No sound leaves your PC any more.** Sections, energy, vocals and cues come from the listening models alone. Gemini no longer hears your songs.
- **One pass per song.** Vocals, drums, bass and the rest are separated once, and the bars and sections are found from those.
- **Graphics cards of every make** on Windows (DirectML), then CUDA, then the processor. The next song is decoded while the present one is listened to.
- Songs analysed before keep their sections and corrections.

### BPM and key are Serato's
- CrateMate no longer measures tempo or key. It uses the tags your files have and never changes them, and it no longer adds a beatgrid.
- The tempo range in Settings and the tempo check of genres are gone.
- Songs without a BPM tag still get cues. Only the quick analysis, for installs without the models, needs one.

### Genre, mood and year in three steps
- **YouTube first, then Gemini for 30 songs at a time, and a Google search only where it's needed.** You choose how readily it searches: Ultra-Fast, Balanced or Strict, under Settings → Online services.
- **Mood is looked up too** and written into the file. A mood another program wrote stays.
- **Google's limits hold up nothing.** Songs that couldn't be asked about are finished later by themselves.
- **Genre rules** under Settings → Genres & countries: keywords, typical artists and the country of each genre. Electronic, Caribbean and African styles come with rules, and you can add your own.
- **Tag sources** shows which share of your songs each step settled.

### One write per song
- Autopilot has five stages instead of seven. Tags are looked up while a song is listened to, and tags, cues and comment go into the file together. Undo takes them all back.

### Start screen
- **The app greets you with an animated start screen** while its engine starts. A click or any key skips it, and it stands still when animations are switched off in Windows.

## v3.3.0 — Faster, more precise, and fixes problems by itself

### Tags you can trust
- **Only genre and year are looked up online.** Covers, artist, title, album and mood are no longer fetched. Names come from the file name, and covers already in your files stay. “Fix missing covers” and `--fix-covers` are gone.
- **Two sources must agree.** Google, YouTube Music and YouTube are compared for genre and year. Where they contradict each other, Google searches again, is told what each one says, and decides from the pages it finds.
- **The year is that of the first release,** not of a remaster, a best-of or an upload. A remix gets the year the remix came out.
- **The right recording.** Live, karaoke, sped-up and other takes no longer pass their tags on, and the length of your file helps to tell versions apart.
- **Genres are checked against the sound.** A House track at 174 BPM is questioned, and Gemini also says what genre it hears.
- **Doubtful tags wait in one short list,** “Check these tags” in Library health. They fill an empty tag, but never replace one you have. What you pick stays.
- **It learns from you.** A genre you correct is used for the artist's other songs too.

### More precise cues
- **Songs that were cut or edited** get an exact beat grid for each part, so cues stay on the beat after the cut. In a test with 45 songs marked by people, the bars were right in 40 instead of 37.
- **Half and double speed** also go by genre: R&B, soul or reggae isn't counted at 134 BPM, and Drum & Bass isn't counted at 87.
- **A second listen where it matters.** Your PC checks what Gemini hears against the drums, bass and changes it measures. Where they don't fit, Gemini gets a few bars around the change again and picks the exact spot.
- **Your own style.** After five songs with cues you set yourself, new songs get theirs on the same pads and places.
- Songs analysed before keep their sections.

### Song structure in your library
- **Every analysed song shows its parts** as a small coloured bar in the track list. Click a part to play the song from there.
- **Sort by structure:** longest or shortest intro, earliest or latest drop, longest outro. Click the “Structure” heading.
- **Better next songs.** “Compatible next tracks” also looks at how one song's end goes over the next one's start: a long outro over a long intro counts for a song, two voices at once against it.
- Country is no longer a column by default, as the genre already names it. “Columns” brings it back.

### Faster, and it never loses its place

- **Pause and go on later.** Every long task has a Pause button. After closing the app, a crash or a power cut, CrateMate goes on where it stopped, and what was done before stays one step you can undo.
- **Auto-Cue does about half the work per song.** Three short parts are enough to find the beat of a song with a steady tempo; when they leave any doubt, the whole song is heard as before. Autopilot also listens to songs while it still searches tags for others.
- **Tags are found faster, and songs aren't left out.** Google is asked about several songs in one request. At its limit, CrateMate slows down instead of giving up, and songs that were missed are tried again later by themselves.
- **Library health fixes what it finds.** Damaged files are repaired where the sound can be saved, and missing genres and years are filled in. What you entered yourself is never changed. What can't be repaired is listed with the reason.
- **Songs missing from Serato crates are found by themselves,** on all your drives. When several files could be the right one, Gemini helps choose, and the length must match too.
- These fixes run in the background while nothing else does, never while Serato DJ is open. They are one step in History, and what you undo isn't done again. The switch and a preview are in **Settings → General**.

## v3.2.0 — Simpler, and it does more by itself

- **Auto-Cue can listen with Gemini,** so your PC no longer has to do the slow part. With a Gemini key, it gets a small mono copy of each track and names the sections, vocals, energy and mood, and your PC puts every cue on beat 1 of a real bar. Autopilot, the track view, energy crates and moods use it too. Without a key your PC does it all, as before; without internet it uses the quick way, says so, and asks Gemini again later. Tracks analysed by 3.1 keep their sections.
- **A much smaller app window that does more by itself.** Five sections instead of eight, and four Settings tabs instead of six. Importing, tags, covers, genres, renaming, duplicates, fake bitrates and moods no longer have pages of their own: Autopilot does them all, on what you drop or on the whole library with **Fix all now** on Home and in Library health. Old links and searches lead to the right place.
- **One best way for everything.** All tag sources are always asked at once, genres always carry their country, and Auto-Cue always writes cues, comments and crates. The switches for slower ways are gone. Cues you made yourself are still kept, and Preview and Undo work as before.
- **Watch folders run all of Autopilot** on new songs: quality, duplicates, cues and crates too, not only names and tags. Folders you watched without Autopilot are now handled by themselves too.
- The command line keeps every single step.
- **Bars are found far more reliably** when a track is analysed the quick way, and half or double tempo is put into the range from Settings.
- When two tag sources answer at almost the same moment, the first one is now always used.
- **Post-Chorus, Groove and Break are back,** and Build-Up is called Buildup.
- Sound analysis starts faster and no longer crashes on some PCs.

## v3.1.0 — Sections and cues that follow the music

- **14 section types for DJs:** Intro, Build-Up, Drop, Main Drop, Verse, Pre-Chorus, Chorus, Breakdown, Bridge, Solo, Instrumental, Vocal Break, Fade Out and Outro. "Groove", "Post-Chorus" and "Break" are gone; saved cue presets and corrections that use them still work.
- **Sections in whole phrases.** Every section starts exactly on a downbeat, and lengths of 4, 8 or 16 bars are preferred unless the change is clearly heard elsewhere.
- **Sections learn from a song's repeats.** Verses and choruses that come back are recognised by their melody and chords, so a change heard in one round is found in the others, and each song decides for itself where verse ends and chorus begins.
- **Your corrections stay.** Sections you rename, split or merge are kept when you save, also after renaming or moving the file or analysing it again. "Use detected" goes back, and Undo works.
- **Each section shows its drums, bass, vocals and other energy,** and a microphone where someone sings.
- **Better cues.** The automatic and mix-point presets now mark Mix-In, Mix-Out, and where vocals come in and go out. Your own cues are still kept unless you choose to overwrite them.
- **Track view:** bar lengths on the waveform, a section meter that counts the bars to the next section while you play, and a button for every kind of section.
- Tracks are listened to once more for this, the next time they go through Auto-Cue.

## v3.0.0 — Serato, crates, a library browser and an assistant

### Autopilot: drop music, get it done
- **Drop files, folders, playlists or Serato crates anywhere on the window.** CrateMate cleans the names, finds the tags, checks the sound quality, removes duplicates, sets cue points, writes comments and fills your Serato crates. You see every stage live and can cancel at any time.
- **One undo** takes back the whole run, or only its last stages. **Preview** shows everything first.
- On the command line, `cratemate <folder>` now runs Autopilot. The old behaviour is `cratemate <folder> --import-only`.

### Better tags
- **CrateMate keeps looking.** Tracks still missing something are searched again on Google and YouTube, with other spellings. What can't be found is listed and can be retried.
- **Music videos and more formats:** tags for MP4, M4V, MOV, MKV, WebM, AVI, WMV, MPG, VOB, TS, FLV, and for WMA, AAC, WavPack, APE and other audio. Sound and picture are never re-encoded. Tags for files that can't hold any (MPG, VOB and similar) are kept in CrateMate.
- The preview shows which source each tag came from.
- **Loudness** (LUFS and ReplayGain) is written to the tags, and duplicates found by sound keep the copy with the best real quality.

### A tidier app
- **Eight clear sections.** Related pages are tabs of one section, Settings has tabs too, and a home page shows what needs attention.
- **Keyboard and mouse:** right-click tracks and crates for everything you can do with them, go back and forward with the mouse or Alt+arrows, and press F1 for all shortcuts.
- **Fits any window**, remembers its size, and goes full screen without the taskbar (F11).
- **Track view:** play a song with its waveform, sections, vocals and cues, and correct them on the spot.
- The library list stays quick with tens of thousands of songs.
- **Rekordbox and Traktor:** export cues, beatgrids and playlists.

### Auto-Cue & Energy Crates
- **Much more accurate sections.** Three listening models, which run on your PC, separate the vocals, drums and bass, find the bars and name the sections.
- **Auto-Cue & Energy Crates.** CrateMate listens to each track, finds its tempo, bars and sections (Intro, Verse, Buildup, Drop, Breakdown, Outro and more) and sets up to 8 colour-coded Serato hot cues exactly on the beat, in MP3 and FLAC files. Run it on the whole library, on all your Serato crates at once, on one crate, or on a folder or track.
- **See it and change it first.** The preview shows every track as a coloured timeline with its vocals and cues. Click a section to rename, split or merge it, change its energy, or move a cue.
- **Cue presets:** Automatic, Mix points, Vocal sections, or your own: CrateMate can **learn from tracks you cued yourself** and repeat your pattern.
- **Energy comments** such as `[E8] [Vocal] [16B Intro] Intro→Drop→Outro` for Serato smart crates. Your own notes stay.
- **Energy crates in Serato** by energy, intro length and vocals. Your crates are backed up first and never removed.
- Cues you set yourself are kept unless you choose to overwrite them, and everything can be undone.

### Serato stays in step
- **Serato follows your files.** When CrateMate renames, moves, converts or removes a file, your crates and Serato's library are updated too, so tracks no longer show up as missing. New tags reach Serato as well. If Serato DJ is open, the changes wait until you close it.
- **Serato backups** page: your crates and Serato's library are saved before every change, and any backup can be restored with one click.
- Converting FLACs leaves out tracks that have Serato cue points, unless you say otherwise.

### Your library
- **Browse library:** search, filter and sort every track, and edit tags one by one or many at once. Shows Serato's BPM, key, track colour and cue points.
- **Star ratings and your own labels**, kept in CrateMate.
- **Library health:** what is missing or broken, with the tool that fixes it, and **Fix all now**.
- **Compatible next tracks** for the song you're looking at.
- **Several music folders**, including drives that aren't always connected, and **music videos**.
- **Quick search** with Ctrl+K or /.

### Crate Studio
- **Every crate on every drive in one tree**, with missing songs marked. Drag crates into each other and drag songs into the order you want.
- **Scan & fix missing songs** finds lost songs on all your drives and copies them back, or points Serato to where they are now.
- **Serato's library file is updated too**, so crate songs are listed and wrong "missing" marks go away.
- **Folder → crates**, **Crate → folder**, and crates rearranged by a sentence such as "Organize my Friday crate by genre and then by energy". You see the new tree first.
- **Organize library:** crates by country and genre, decade and year, energy, BPM zone and mood, which keep themselves up to date.
- **Smart crates** fill themselves from rules you click together or type in your own words.
- **Harmonic mix order** puts tracks next to ones that mix in key at a similar tempo.
- **Gig Snapshot:** all crates, Serato's library and CrateMate's database in one ZIP.

### Genres from all over the world
- **Genres say their country:** Ugandan Dancehall, Naija Afrobeats, UK Drill. The artist's country is found while tagging.
- **Settings → Genres & countries:** 35 countries with their genres to start with, and any country can be added. Your genre list from older versions is replaced by this page.

### New music
- **Compare a song list:** paste a chart or open a CSV to see which songs you have, with store links for the rest.
- **Playlist links:** a Spotify or YouTube playlist, or a YouTube DJ mix with a tracklist, becomes a Serato crate of the songs you own. Spotify needs a free setup step and a Premium account. No music is downloaded.
- **Watch folders:** CrateMate can watch several, and offers new downloads for import. With **Autopilot** they are imported, tagged and put in your playlist and smart crates by themselves.
- **Review first:** the Fix tags preview has a tick box for every single change.

### AI
- **Mood:** every track gets one of five DJ moods from how it sounds. Gemini can listen too, if you like.
- **Sound-alikes:** tracks that sound like the one you pick, or that fit a crate. Worked out on your PC.
- **Assistant:** ask about your music. It suggests crates, searches and tools; nothing changes until you press a button.

## v2.1.1 — Missing tags are fetched from Google

- **Choose when Google is used** (Settings → Tag sources): **Every track — fastest** (Google races YouTube on every track and searches ahead), or **Only when YouTube falls short**. In the second mode, YouTube goes first and Google is asked only for the genres and years YouTube can't find, using far fewer Google searches.
- **Your own genre list** (Settings → Genres): tracks are only ever tagged with a genre from the list. Google, YouTube and AI genre tagging all pick from it, and other spellings are mapped onto it (dnb → Drum & Bass, Afro-Pop → Afrobeats, Melodic Techno → Techno if only Techno is listed). A genre that isn't listed is left blank rather than guessed. The default list adds Afrobeats, Amapiano, Gqom, Bongo Flava, Hip Hop, R&B, Dancehall, Reggae and Reggaeton to the electronic genres.
- **Strict answer format for Google:** Gemini fills in a fixed form (found, artist, title, genre, year), so answers can't be lost to a formatting slip. If a model doesn't support this alongside Google Search, CrateMate switches to reading plain answers automatically.
- A release year in the future is never written.

- **Google follow-up search:** when a track still has no genre or year after the sources race, Google searches again, harder: Beatport, Traxsource, Discogs, Apple Music, Bandcamp, SoundCloud and other spellings of the names. Its answer fills only the gaps, and tags already found are kept. The Tag sources summary shows how many tracks it filled.
- **Google no longer gives up on a busy moment:** "too many requests" and Google server errors are retried after a short wait (honouring Google's Retry-After). Google is switched off for the run only when the key is refused or the quota is still exhausted after retrying. A track hit by a server error isn't remembered as "not found", so the next run asks again.

## v2.1.0 — Tags from Google Search (AI) and YouTube

### Tag sources: Google Search (AI), YouTube Music and YouTube
- **Three sources, working as a team.** Every track is looked up by **Google Search (AI)**, **YouTube Music** and **YouTube** at the same time. The first to answer with both **genre and year** tags the file, and the others move on to the next file.
- **Google Search (AI)**: Gemini runs a live Google search for each track (the same engine as Google's AI Mode) and reads the genre, release year, artist and title from the results. Answers that didn't come from a search are ignored. It uses the built-in Gemini key, or your own.
- **Faster**: Google is searched a few tracks **ahead**, 4 at a time, so its answer is usually waiting when the file comes up. Files already in the library are never searched, and every answer is cached.
- **YouTube Music** gives the official artist and title, the album's release year and cover art. **YouTube** reads the genre from the words in video tags (Techno, Tech House, Afrobeats, Amapiano…), and names and year only from official videos.
- **Artist and title are fixed again**, on import and in Fix tags, but only on a sure match: casing and punctuation, or a full collaboration credit, never dropping a co-artist or a subtitle. Your mix (Extended Mix, a remixer's name) is always kept, and Fix tags renames the file to match. All of it can be undone.
- **BPM, key and cues are left to your DJ software** (Serato, Rekordbox, Traktor). CrateMate doesn't fetch them.
- **Removed:** Deezer, Spotify, Discogs and MusicBrainz, along with the Spotify and Discogs keys. Gemini is the only key left.
- AI genre tagging now takes its hints from YouTube video tags.
- When the Gemini quota runs out, CrateMate says so once and carries on with YouTube for the rest of the run.

## v2.0.0 — CrateMate for Windows desktop

CrateMate is now a real **Windows desktop app** with an installer. Download **`CrateMate-2.0.0-Setup.exe`**, run it, and you're ready to go. No admin rights, no Python, no command line. FFmpeg is included.

### The new app
- **Dashboard**: tracks in your library, the trash, undo steps and connected services at a glance, a setup checklist, and one-click access to every tool.
- **Every feature has its own page**: Import, Clean up source folder, Fix tags, Find missing covers, Remove duplicates, Convert FLAC to MP3, Batch rename, AI genre tagging and Detect fake bitrates. Each page explains what the tool does and what's safe.
- **Preview first**: every tool that changes files has a Preview button that shows exactly what would happen. Results appear as tables (tag changes old → new, duplicate groups with the copy that's kept, fake-bitrate verdicts with estimated real quality, genre breakdown charts).
- **Clear confirmations**: before files are moved, renamed or deleted, a dialog lists the exact files.
- **Live progress** with time remaining and a **Cancel** button that stops safely after the current file. Anything already done is recorded and can be undone.
- **History & trash**: every operation can be undone, newest first. See how much space the trash uses and empty it when you're sure.
- **Settings**: choose the library with a folder picker, add API keys (masked, stored only on your PC), and check FFmpeg status.
- **Built-in API keys**: release builds can include Gemini/Spotify/Discogs keys from repository secrets, so the app works right after installing. Your own keys always take priority.
- Closing the window during an operation asks first and stops it safely.
- **Drag and drop**: drop a folder (or any track in it) onto the window to use it. It opens Import from any page, or fills in the folder on the current tool.
- **Light and dark themes**: follows Windows' setting by default, or choose one in Settings.
- **Automatic updates**: the app checks for new versions in the background, shows what's new, and installs with one click (**Install & restart**). Updates are signature-checked before installing. Checks can be turned off in Settings → Updates.

### Tag sources
- **Five tag sources, first answer wins:** Deezer, Spotify, YouTube Music, Discogs and MusicBrainz are asked **at the same time**. The first to answer with both **genre and year** tags the file (plus cover art), and the others move on to the next file. Each source can be switched off in Settings.
- Import results show the year and which source tagged each file, and every import, Fix tags and Find covers run ends with a **Tag sources** summary: how often each source tagged first and its average answer time.
- Online sources now only supply genre, year and artwork: artist, title, album and filenames always come from your files.
- Deezer, YouTube Music and MusicBrainz need no key; Spotify and Discogs are used when their keys are set. Where YouTube Music's song search is empty, official YouTube music videos are used (never user uploads).
- iTunes is no longer used.
- Stricter matching: a track with a different artist but a similar title (e.g. "Leod – Vortex" vs "Leon Seidel – Veiled Vortex") is no longer accepted.

### Under the hood
- Built with **Tauri 2 (Rust) + React + TypeScript**. Small installer, native window, uses Windows' built-in WebView2.
- The proven Python core runs as a hidden background engine, so every feature behaves exactly as in 1.5 and passes the same tests. New: engine protocol tests and UI tests that drive the real app.
- Operations that are cancelled midway (fix tags, batch rename, AI genres) now always save their undo log.

The command-line `CrateMate.exe` and its zips are still published for scripting and portable use.

## v1.5.0 — Windows app

First release with a standalone **Windows app**: download the zip, unzip, double-click `CrateMate.exe`. No Python needed.

There are two downloads:
- **`…-windows-x64-with-ffmpeg.zip`** (recommended) includes an LGPL FFmpeg build, so FLAC → MP3 conversion and fake-bitrate detection work straight away.
- **`…-windows-x64.zip`** is smaller. Install FFmpeg yourself if you need those features (`winget install Gyan.FFmpeg`).

This release also fixes problems found in a full review of every feature. Several of them could delete or overwrite files.

### Nothing is deleted outright any more
- **New trash.** Duplicates, cleaned-up source files and converted FLACs are moved to a hidden `.cratemate-trash` folder on the same drive instead of being deleted. Undo puts them back. **`t` Empty trash** (or `--empty-trash`) frees the space when you're sure.
- **Undo history.** The last 20 operations can be undone one step at a time (press `u` again to go further back). Before, only the most recent operation could be undone.
- **Everything is undoable:** import, Fix tags (tags *and* filenames), Remove duplicates, Clean up source folder, FLAC conversion, Batch rename and AI genre tagging.
- Emptying the trash also removes the undo steps that needed those files, so undo can never half-reverse an operation.

### Data-safety fixes
- **Clean up source folder could delete your library.** If the library was inside the source folder (for example, source `~/Music` with library `~/Music/DJ_Library`), each library file matched itself and was offered for deletion. Library files are now never considered.
- **Clean up source folder deleted remixes you hadn't imported.** A source file `Track (Bob Remix)` matched `Track (Original Mix)` in the library. Matching now includes the version.
- **Remove duplicates deleted different tracks.**
  - Named remixes, VIPs, dubs, acapellas and instrumentals were treated as duplicates of the original. They're now kept as separate tracks. Only generic labels (Original, Extended, Radio, Club, Remastered) are treated as the same track.
  - The fuzzy pass matched "Part 1" with "Part 2". Titles that differ by a number are no longer fuzzy-matched.
  - It deleted files with no confirmation. It now shows the whole plan and asks you to type `YES` first.
- **AI genre tagging could overwrite every genre with "Other".** If a Gemini batch failed, every track in it was tagged "Other" and, with organize on, moved into an `Other/` folder. Tracks in a failed batch are now left as they were.
- **Import removed good artwork.** Embedded cover art was always stripped, even when no replacement was found. Real artwork is now kept, and only tiny placeholder images are removed.
- **Re-importing with `--mp3` copied FLACs again** each time, because the existing `.mp3` wasn't detected. Fixed.
- Importing a folder that contains the library no longer imports the library into itself.
- Undo no longer overwrites a file that has since appeared at the original location.
- macOS `._` AppleDouble junk files (common on USB sticks) are no longer imported as tracks.

### Windows support
- Colors and the progress bar work in the classic Windows console. VT mode is turned on, and colors are turned off automatically when output isn't a terminal or `NO_COLOR` is set.
- Fixed crashes from Unicode characters (♪ █ → ✓, accented filenames) on cp1252 consoles, in redirected output, and in the bitrate report.
- Config is stored in `%APPDATA%\CrateMate`. An existing `~/.config/cratemate` is still used. `CRATEMATE_CONFIG_DIR` overrides the location.
- Case-only renames (`dj x` → `DJ X`) now work. Windows treats paths as case-insensitive, so these renames were silently skipped before.
- Filenames are safe on Windows:
  - control characters are removed
  - very long names are shortened
  - reserved device names (CON, NUL, COM1…) are avoided for folders
- Paths pasted with quotes (Explorer's "Copy as path") are accepted.
- The folder picker opens in front of the console window.
- FFmpeg install hints match your OS, and `ffmpeg.exe` placed next to the app is found.
- A crash shows the error and waits for Enter, so the window doesn't close straight away. Ctrl+C cancels the current operation and returns to the menu.

### Other fixes and improvements
- **Faster re-imports.** Files already in the library are skipped *before* any online lookups.
- **iTunes results are cached on disk for 60 days**, so Fix tags, Fix covers and repeat imports don't use up Apple's ~20 lookups per minute again.
- **Clear Gemini errors.** A wrong model name or API key now gives one plain explanation with what to change, instead of repeating the same error for every batch.
- **Long Windows paths.** Very long names are shortened to stay under Windows' 260-character path limit. The `.exe` also supports long paths when they're enabled in Windows.
- **iTunes rate limiting:** large imports used to report "no match" silently after about 20 lookups. CrateMate now backs off and retries. It stops asking iTunes for the rest of the run if requests keep being refused, and caches repeated lookups.
- **Gemini API key no longer leaks into error messages.** It's now sent in a header instead of the URL. Set `GEMINI_MODEL` to choose the model.
- Spotify and Discogs were searched with the track title as the artist when the artist was unknown. Fixed.
- One unreadable or locked file no longer stops a whole import.
- If a rename fails in *Fix tags*, CrateMate now reports that the tags were still saved.
- Imports and *Fix tags* renames can be undone.
- New menu options:
  - `o` opens the library folder
  - Settings → 7 opens the config folder
  - in Settings, enter `-` to clear an API key
- The menu shows the updated library track count after each operation.
- Gemini options are hidden or explained when no key is set.
- The FLAC → MP3 question is only asked when FFmpeg is installed.
- The broken "Preview waveform loader" was replaced with a preview of the progress bar.
- New CLI options: `--version`, `--yes` (for scripts), and `--keep-flac`.
- Clearer CLI errors:
  - running two operations at once is now an error
  - options used without the operation they need (`--organize` without `--ai-genres`, for example) now give an error instead of being ignored
- The "Spotify keys missing" warning is accurate again: iTunes still provides artwork and tags without them.
- New offline test suite, run on Windows and Linux in CI. Each build also runs an end-to-end test of the real `.exe` on Windows: import, duplicates, trash, undo and FLAC → MP3 with the bundled FFmpeg.
- Optional code signing for the `.exe` (add the certificate as repository secrets; see the README).
- Project links now point to this repository.
