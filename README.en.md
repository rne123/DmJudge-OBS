<h1 align="center">DmJudge OBS</h1>

<p align="center">
  <a href="README.md">한국어</a>
  &nbsp;·&nbsp; <b>English</b>
  &nbsp;·&nbsp; <a href="README.ja.md">日本語</a>
  &nbsp;·&nbsp; <a href="README.zh-CN.md">简体中文</a>
  &nbsp;·&nbsp; <a href="README.zh-TW.md">繁體中文</a>
</p>

<p align="center">
  <b>See how many ms early or late you hit each note in DJMAX RESPECT V,<br>and find out where and why you lost points after the song.</b><br>
  Nothing is drawn over the game screen.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows-10_·_11-3ab7ff" alt="Windows 10 · 11">
  <img src="https://img.shields.io/badge/buttons-4B_·_5B_·_6B_·_8B-6fcf7f" alt="buttons 4B · 5B · 6B · 8B">
  <img src="https://img.shields.io/badge/license-MIT-8d94a3" alt="license MIT">
</p>

<p align="center">
  <b><a href="https://github.com/rne123/DmJudge-OBS/releases/latest/download/DmJudge-OBS.zip">⬇️ Portable download</a></b>
  &nbsp;·&nbsp; <b><a href="https://github.com/rne123/DmJudge-OBS/archive/refs/heads/main.zip">⬇️ Installer download</a></b>
</p>

> [!WARNING]
> <b>All translations here and in the app are 100% AI-made, so there may be mistakes.</b>
> If something looks wrong, please tell us in [Issues](https://github.com/rne123/DmJudge-OBS/issues).

> [!IMPORTANT]
> <b>Portable version: it opens in Korean at first, and the language menu appears after updating.</b>
> 1. Click the <b>bell 🔔</b> at the top right → <b>[업데이트하기]</b> (Update)
> 2. After it restarts: <b>[설정]</b> (gear icon) → <b>[Language]</b> → <b>English</b>

<p align="center">
  <img src="images/en/hero.png" width="100%" alt="DmJudge">
</p>

<details>
<summary><b>Everything on one page</b></summary>
<br>

<img src="images/en/overview.png" width="100%" alt="Everything on one page">

</details>

| When you wonder | DmJudge |
|---|---|
| How far off was that? | Shows the <b>ms</b> and FAST / SLOW the moment you hit (in OBS) |
| What should my judgement timing be? | <b>Recommends a number</b> from your own play |
| Where did I lose points? | Points out sections and patterns in the <b>[Mistake review]</b> and <b>[Graphs]</b> |
| How did I actually play it? | Overlays your key presses on the chart in the <b>[Replay]</b> |
| Isn't it hard to set up? | Play one song with the <b>[Tutorial]</b> and it finds the gear and note skin by itself |

> This is an unofficial fan-made tool. It is not affiliated with NEOWIZ or DJMAX.
>
> The full update history is in the [Korean README](README.md).

<b>Other editions</b>
- [DmJudge](https://github.com/rne123/DmJudge/blob/main/README.en.md): shows the indicator right over the gear
- [DmJudge Pure](https://github.com/rne123/DmJudge-Pure/blob/main/README.en.md): no indicator at all, results only after the song

## Getting started

| | Portable | Installer |
|---|---|---|
| <b>Download</b> | <b>[⬇️ Portable download](https://github.com/rne123/DmJudge-OBS/releases/latest/download/DmJudge-OBS.zip)</b> | <b>[⬇️ Installer download](https://github.com/rne123/DmJudge-OBS/archive/refs/heads/main.zip)</b> |
| <b>Start</b> | Unzip → double-click <b>`START.bat`</b> | Unzip → double-click <b>`INSTALL.bat`</b> (5-10 minutes, first time only) → then use <b>`DmJudge OBS`</b> on the desktop |
| <b>Size</b> | About 63 MB | About 3 MB (downloads Python and components during setup) |

Both have the same features.

1. Download one of them and unzip it.
2. Double-click <b>`START.bat`</b> (portable) or <b>`INSTALL.bat`</b> (installer).
   - If Windows shows a blue "Windows protected your PC" box, click <b>More info → Run anyway</b>.
   - The setup runs by itself, in English unless your Windows is in Korean. When it stops at the end, press Enter to start DmJudge.
3. Switch the language (see below).
4. Run DJMAX in <b>Borderless Windowed</b> mode, press <b>[Tutorial]</b> and follow the steps.

<details>
<summary><b>Installation details</b></summary>
<br>

<b>Portable</b>

1. <b>[Download the portable version](https://github.com/rne123/DmJudge-OBS/releases/latest/download/DmJudge-OBS.zip)</b> (about 63 MB, with Python and all components included).
2. Right-click the zip → <b>Extract All</b>, and choose a folder such as the desktop.
3. Double-click <b>`START.bat`</b> in the extracted folder.
4. To make a desktop shortcut, double-click <b>`INSTALL.bat`</b> once.
5. If the bell at the top right has a red dot, update from there.

<b>Installer</b>

1. <b>[Download](https://github.com/rne123/DmJudge-OBS/archive/refs/heads/main.zip)</b>, then right-click the zip → <b>Extract All</b>.
2. Double-click <b>`INSTALL.bat`</b> in the extracted folder. The black window does everything: it installs Python if it is missing, installs the components, and puts a <b>`DmJudge OBS`</b> shortcut on the desktop. When it is done, press Enter and DmJudge starts.
3. From then on, use the <b>`DmJudge OBS`</b> shortcut.

- Settings and records are saved in <b>the folder you extracted</b>. Don't delete it.
- To use another edition too, extract it into a different folder. Each folder keeps its own settings.
- To uninstall, delete that folder and the desktop shortcut. Python stays installed. If you don't need it, remove it from the Windows app list.
- If setup fails, take a picture of the black window and post it in [Issues](https://github.com/rne123/DmJudge-OBS/issues).

</details>

### Switch to English

The portable version starts in Korean. The installed version starts in your Windows language (English if it is not one of the five).

1. <b>Portable only:</b> update first, because the download does not have the language menu yet. Click the bell at the top right, then <b>[업데이트하기]</b> (Update). DmJudge restarts by itself.
2. Click the gear icon <b>[설정]</b> (Settings) in the left menu.
3. Click <b>[Language]</b> at the top and choose <b>English</b>. It changes right away.

If your game is not in Korean, press <b>[Get song titles]</b> on the same page once, so DmJudge can recognize songs by their titles in that language.

<p align="center"><img src="images/languages.png" width="100%" alt="DmJudge in English, Japanese, Simplified Chinese and Traditional Chinese"></p>

### What the tutorial does

1. <b>Play one song</b>: enter the same judgement timing, note output time and keys as in the game. DmJudge finds the gear, the judgement line and the note skin while you play.
2. <b>Sync with the game</b>: turn on the game's FAST/SLOW guide, then play two songs, whichever way is easier. Either play an easy chart (MX 10 or lower) once early and once late on purpose, or play two hard charts badly enough to end around 70-80%. The sync offset is <b>not</b> the game's judgement, so never enter it in the game's settings.
3. <b>Measure by ear</b>: play AURORA 4B NORMAL by sound only to get a recommended note output time.
4. <b>Try auto center</b>: play one or two easy songs comfortably to get a recommended judgement timing.

If you change your note skin or gear position, do the "play one song" step again.

<details>
<summary><b>Tutorial details</b></summary>
<br>

| Steps | Playing one song |
|---|---|
| <img src="images/en/tutorial1.png" width="420" alt="Tutorial steps"> | <img src="images/en/tutorial3.png" width="420" alt="Finding everything while you play one song"> |

- Run DJMAX in <b>Borderless Windowed</b>. Windowed mode also works if the game window is 1176×664 or larger and fully inside the main monitor. Exclusive fullscreen may not be captured.
- You can close the tutorial and continue later.
- <b>Sync</b>: use a song you can play comfortably (MX 10 or lower). Play one song early on purpose and one late on purpose.
- <b>Measure by ear</b>: play AURORA 4B NORMAL by sound only, then enter the recommended note output time.
- <b>Auto center</b>: play one or two easy songs comfortably, then enter the recommended judgement timing.
- The last step shows where the graphs, mistake review, records and settings are.
- An 8B song with no trigger or side notes may be read as 6B by <b>[Auto]</b>. Choose <b>[8B]</b> at the top for those songs.

<img src="images/en/tutorial4.png" width="420" alt="1"> <img src="images/en/tutorial6.png" width="420" alt="2">

<img src="images/en/tutorial7.png" width="560" alt="Recommended note output time after measuring by ear">

</details>

## Features

- <b>OBS indicator</b>: a bar and a number show how far each note was from the center, only in OBS. Go to <b>[Settings]</b> → <b>[Indicator]</b> → <b>[Copy address]</b>, then in OBS add a <b>Browser</b> source and paste the address. Use the width and height shown on that page.
- <b>[Judgement line]</b>: your average early (+) / late (−) timing, and the recommended judgement timing with the accuracy you could expect.
- <b>[Auto center]</b>: play comfortably and it finds the timing that suits you. It never changes the game's settings for you.
- <b>[Mistake review]</b>: opens after a song and explains where you lost points, which patterns you miss often, your habits across songs, and how to fix them. The <b>[Original]</b> button shows the text before translation. <b>[Long-term weak spots]</b> shows patterns where your timing keeps varying more across many songs, and <b>[Similar charts]</b> suggests charts with a similar graph and a constant within 1.1: same or higher in the top row, lower in the bottom row. Chart data is downloaded from [EZ2PATTERN](https://ez2pattern.kr) only when you press <b>[Download data]</b>.
- <b>[Graphs]</b>: error distribution, song flow, density and patterns.
- <b>[Replay]</b>: your key presses over the chart, with loops and 25-200% speed.
- <b>Records</b>: with <b>[Save automatically]</b> (on by default), the result screenshot and data of every song stay on your PC.
- Nine color themes.

<table>
<tr>
<td width="46%"><img src="images/en/coach.png" width="100%" alt="Mistake review"></td>
<td width="54%"><img src="images/en/graph.png" width="100%" alt="Graphs"></td>
</tr>
</table>

<details>
<summary><b>Indicator: connecting OBS, options</b></summary>
<br>

<img src="images/en/indicator.png" width="100%" alt="FAST / SLOW">

<img src="images/en/indicator_tab.png" width="640" alt="Indicator settings">

1. Check that the OBS indicator (browser source) is on. It is on by default. Press <b>[Copy address]</b>.
2. In OBS, choose <b>+ → Browser</b> under Sources and paste it into URL (`http://127.0.0.1:8777/`).
3. Enter the width and height shown as the browser source size at the bottom of the page. With the default gear at 1080p it is about 225 × 58.
4. Place it anywhere in your OBS scene. The background is transparent.

- <b>[Size %]</b>: don't stretch the source in OBS. Change this number, then enter the new size in OBS. Shrinking it in OBS hides the faint lines.
- <b>[Open in browser]</b>: preview it in a web browser. You can keep it on a second monitor while you play.
- Nothing is drawn while OBS or a browser is not connected, so it adds no load.
- You can hide the bar and show <b>only FAST / SLOW</b>.
- <b>Line duration / Text duration</b>: how long hit lines, the FAST / SLOW text and the ms number stay. <b>[Text size %]</b> changes the text size.
- <b>[FAST/SLOW text]</b> and <b>[ms number]</b>: when to show them (outside the FAST/SLOW range, outside the 100% range, outside Normal, Hard or Max 100%, never, and so on).
- <b>[Line fade]</b> and <b>[Text fade]</b>: how quickly old lines and text fade.
- <b>[Swap FAST/SLOW colors]</b>: the default is blue for FAST and red for SLOW.
- The latest note is a <b>thick line</b>: <b>yellow</b> inside the FAST/SLOW range, <b>orange</b> outside it.
- The <b>gray arrow</b> under the bar is the average of your last 20 notes.

</details>

<details>
<summary><b>Judgement line page</b></summary>
<br>

<img src="images/en/judgeline.png" width="720" alt="Judgement line page">

- <b>[My judgement line]</b>: how many ms early (+) or late (−) you hit on average, and how much it varies (±ms). The <b>[Normal]</b> <b>[Hard]</b> <b>[Max]</b> buttons change the 100% range and the FAST/SLOW range together.
- <b>[This song]</b>: number of FAST and SLOW notes (outside the FAST/SLOW range) and estimated accuracy.
- <b>How far to trust it</b>: when the result screen is read, this card shows how closely the counts match the game's result. If the match is low, check the sync, the judgement type and the note skin. Ladder shows only a score, so the game score and the estimated score are shown side by side.
- <b>[Recommended judgement time]</b>: shown for <b>[This song alone]</b> and for <b>[Collected this time]</b> (everything since <b>[Reset]</b>), with the accuracy you could expect.
- <b>[Measure by eye]</b> / <b>[Measure by ear]</b>: choose under <b>[How to measure]</b>. When measuring by ear, the recommendation is for the note output time.
- <b>[Ear timing lock]</b>: when you change the judgement timing, the note output time moves by the same amount, so the rhythm you set by ear stays the same. Change both numbers in the game too.
- Estimated accuracy uses the game's own scoring: 1,000,000 points ÷ number of notes, times the judgement %. BREAK gives 0 points, and decimals are dropped at the end.

</details>

<details>
<summary><b>How to use auto center</b></summary>
<br>

1. Sync first, then turn off the game's FAST/SLOW guide for now. If you play while watching it, you won't get your natural timing.
2. On <b>[Judgement line]</b>, press <b>[Turn on auto center]</b> and play one or two easy songs comfortably.
3. Change the game's setting to the number shown after the song, then press <b>[Changed in game]</b>.
4. Turn auto center off. You can turn the game's FAST/SLOW guide back on.

- If <b>[Measure by ear]</b> is selected, it gives the note output time instead.
- It is off by default.

<img src="images/en/autocenter.png" width="640" alt="Recommended number after one song with auto center">

</details>

<details>
<summary><b>Timing, 100% range and sync</b></summary>
<br>

<img src="images/en/judge.png" width="640" alt="Timing and sync page">

- <b>Judgement timing (by eye)</b>: play comfortably with auto center on, or play with the game's <b>sound off</b> (<b>[Measure by eye]</b>), then use the recommended number.
- <b>Note output time (by ear)</b>: choose <b>[Measure by ear]</b> and play <b>a very easy song (AURORA 4B NORMAL) by sound only</b>. Turning key sounds off is recommended. Ideally, your keyboard's tapping sound lines up exactly with the song. Set this first and turn on <b>[Ear timing lock]</b>, and you won't have to measure it again when the judgement timing changes.
- The judgement timing and note output time in DmJudge <b>must always be the same as in the game</b>.
- <b>[100% range]</b>: the range where the game gives MAX 100%. The game decides it, so change it only when you play with Hard or Max judgement (Normal ±41.67 / Hard ±20.83 / Max ±10.42). In Ladder and Versus it is set automatically from the judgement label on the play screen.
- <b>[FAST/SLOW range]</b>: set it however you like. A narrower range is stricter practice. DmJudge never changes it by itself.
- <b>[Indicator ms number]</b>: choose when to show the ms number. There is also an option that colors notes by a stricter judgement, so you can see notes outside the Hard range while playing on Normal.
- <b>Per game mode</b>: under <b>[Settings set]</b>, choose <b>[Separate per game mode]</b> to keep separate timing, sync and ranges for Freestyle, Ladder, Versus Match and Mission. The default is <b>[One set]</b>.
- <b>Sync</b> is the gap between DmJudge and the game. <b>It is only for DmJudge, so don't enter it in the game.</b> Press <b>[Sync with game]</b> and play <b>two songs</b>. It changes only when you press the button. <b>[How to sync]</b> explains the steps.
  1. Turn on the game's FAST/SLOW guide, and enter the same judgement type and timing in the game and DmJudge.
  2. With a comfortable song (MX 10 or lower), play <b>one song early on purpose</b> (many FAST and 90%) and <b>one late on purpose</b> (many SLOW and 90%).
  3. Enter the recommended value. One more normal song checks that the two agree.
  - In simulated tests with different players and PCs, two songs were within 1.5 ms for 95 out of 100 people (within 3 ms on PCs that read keys at only 60 Hz).
- You can also keep a separate sync value for each button mode (4B, 5B, 6B, 8B).
- Note output time, FAST/SLOW range, per-button sync and measuring by ear appear when you check <b>[Show details]</b>.

</details>

<details>
<summary><b>Mistake review</b></summary>
<br>

<img src="images/en/coach_song.png" width="640" alt="What to fix first in this song, and where you lost points">

- After a song, press <b>[Open mistake review]</b> on <b>[Judgement line]</b>. For older songs, choose one from <b>[Played songs]</b> on <b>[Review/records]</b>.
- <b>[Replay this song]</b> at the bottom opens the replay of that song.
- The chart at the top shows which patterns most often fall outside the 100% range, for this song, your last 20 songs, or all songs.
- <b>Where you lost the most points</b> lists the time in the song, the pattern, how far off you were and in which direction, and how to fix it.
- It mainly covers notes outside the <b>Normal 100% range</b>. Notes that are 100% on Normal but not on Hard are listed separately as advanced.
- It checks whether misses are concentrated in one hand, lane or pattern, even when there are only a few.
- Patterns are found from the rhythm of the song, and each note belongs to only one pattern:
  - <b>Trill</b>: two lanes or both hands alternating, 16ths or faster. It still counts with some chords mixed in.
  - <b>Rolls</b>: 32nds or faster / <b>Fast stairs</b>: 16ths or faster in one direction across neighboring lanes
  - <b>Jacks</b>: the same lane 3 or more times / <b>Minijacks</b>: the same lane twice in 16ths at 130 BPM or more
  - <b>Trig mix</b> (8B): one hand alternating between a trigger and a three-lane chord, 12ths or faster, two sets or more
  - <b>Laser</b>: the center lane in 5B / <b>Paired stairs</b>: two neighboring notes moving one lane at a time
  - <b>Stream</b>: 16th-note flow / <b>Chords</b>: simultaneous notes for a bar or more / also notes hit while holding a long note, and side notes
- Each item is written in this order: <b>where → what went wrong → what is lacking → how to fix it → next goal</b>.
- <b>[My habits]</b>: with more than 5 songs in the same button mode, it finds habits that repeat across songs, such as rushing into stairs or the left hand being too fast in trills. Habits that don't appear in your last 10 songs are removed.
- It also checks whether holding a key too long delays the next note in that lane.
- The guides and studies it is based on are under <b>[Sources]</b> and in [COACH.md](COACH.md) (Korean).

</details>

<details>
<summary><b>Graph types</b></summary>
<br>

Choose one in the graph menu. The table below it shows the count, average, spread, FAST and SLOW for each lane and hand.

- <b>Error distribution</b>: how many notes at how many ms. It widens when a song has notes below 50%.
- <b>FAST/SLOW statistics</b>: how many notes got 100%, 90% … 1% and BREAK
- <b>Song flow</b>: each note is one dot. Where the dots spread out, your timing was unsteady. Big bright dots are notes outside the range. Hover over a dot to see its time and ms.
- <b>Density</b>: notes per second
- <b>Patterns</b>: where each pattern appears in the song. Yellow dashed boxes mark where you lost the most points.
- <b>Song flow + patterns + density</b>: all three together, to see which pattern threw you off

Statistics, graphs and the mistake review are calculated <b>only after the song</b>, so they don't add load while you play.

</details>

<details>
<summary><b>Replay</b></summary>
<br>

<img src="images/en/replay.png" width="420" alt="Your key presses over the chart">

- Open it from <b>[Last song]</b>, <b>[Pick a saved record]</b> or <b>[Played songs]</b>. Your key presses are drawn over the chart rebuilt from your record.
- You can loop a section and change the speed (25-200%). There is no music, only clap sounds.
- On the right you can change the gear size, the note shape (<b>[Box]</b> or <b>[Circle]</b>) and thickness, and the FAST/SLOW and ms text. If the sound is later than the picture, raise <b>[Audio delay]</b>.

</details>

<details>
<summary><b>Saving records</b></summary>
<br>

<img src="images/en/record_tab.png" width="640" alt="Review and records page">

- <b>[Save CSV]</b> saves what you have played so far, and <b>[Load record]</b> opens it again with its graphs, recommended timing and mistake review. In <b>[Played songs]</b>, the top line <b>[Change order]</b> sorts by song name, button mode or difficulty.
- With <b>[Save automatically]</b> on (the default), each song's result screenshot and record go into the `기록` (records) folder, named by <b>song and accuracy</b>. 99.68% becomes `Garakuta_4B_SC_9968_20261229`. Hard judgement is `9968HJ` and Max is `9968MJ`.
- The song title is read with the text recognition built into Windows. If it isn't certain, the file name starts with `확인필요_` (needs checking). Nothing is sent online. Song list: [V-ARCHIVE](https://v-archive.net) OPEN API.
- Songs you restart (F5) or quit are not saved. If you finish a song but the result can't be read, it is kept without a title.
- <b>[Delete played songs]</b> moves the chosen songs to the Recycle Bin and removes them from the statistics and sync recommendations. If you delete the files yourself, they stay in the statistics.
- When a new song pack comes out, a red dot appears on <b>[Update song list]</b>. Press it once.

</details>

<details>
<summary><b>Settings, language and colors</b></summary>
<br>

| Screen & keys | Colors |
|---|---|
| <img src="images/en/settings.png" width="420" alt="Screen and keys settings"> | <img src="images/en/settings_color.png" width="420" alt="Color settings"> |

- <b>[Key settings]</b>, <b>[Calibrate area]</b>, <b>[Preview]</b>, skin options and gear position
- <b>[Game effector FADE]</b>: choose it if you use <b>FADE IN</b>, where notes appear halfway down. Otherwise most notes are missed. Even when chosen, a few notes may be missed in fast songs. FADE IN 2 is not supported.
- <b>[Note skin]</b>: turn on only what applies: <b>[Dark notes]</b>, <b>[Round notes]</b>, <b>[Cat notes]</b> or <b>[Skin with large hit effects]</b>. Leave them all off for normal skins.
- <b>[Keep DmJudge on top]</b>
- <b>[Record keys only while the game is in front]</b>
- <b>[Save diagnostic screens]</b> (off by default): only for reporting note reading problems. It saves the screen at the moment of a problem in the `dumps` folder (up to 40 at a time, about 8 MB each).
- <b>[App colors]</b>: nine themes, applied right away.
- <b>Language</b>: 한국어, English, 日本語, 简体中文, 繁體中文. The translation is 100% AI, so there may be mistakes. The mistake review is translated too, and <b>[Original]</b> shows the Korean text.
- <b>[Note colors]</b>: side track, trigger and note colors for the replay and the tutorial key picture.

<img src="images/en/themes.png" width="100%" alt="Nine color themes">

</details>

<details>
<summary><b>The pages at a glance</b></summary>
<br>

The status line, button modes and notices at the top are always visible. Switch pages from the left menu.

| Page | What's there |
|---|---|
| <b>[Judgement line]</b> | Your timing, recommendations and this song in large text. Timing, measuring method, ear timing lock, auto center and sync can be changed here |
| <b>[Timing & sync]</b> | Judgement timing, note output time, 100% range, FAST/SLOW range, game mode, sync |
| <b>[Graphs]</b> | Graphs, <b>[Played songs]</b>, statistics table, <b>[Load record]</b>, <b>[Save CSV]</b> |
| <b>[Review/records]</b> | Mistake review, replay, saving and loading records |
| <b>[Settings]</b> | Five pages: screen & keys, indicator, window & records, colors, Language |
| <b>[Feedback]</b> | Send a problem or a wish to the developer. You can stay anonymous |

<b>[Reset]</b> at the top clears what was collected and starts fresh. <b>[Pause]</b> pauses the analysis.

</details>

## Troubleshooting

| Problem | What to do |
|---|---|
| <b>It can't read the result screen</b> | Use <b>Borderless Windowed</b> and don't cover the result numbers with the DmJudge window. In windowed mode, keep the game at 1176×664 or larger and fully on the main monitor |
| <b>It misses many notes</b> | If you use the FADE IN effector, choose it in <b>[Settings]</b> → <b>[Game effector FADE]</b>. If not, do the tutorial's "play one song" step again. FADE IN 2 is not supported |
| <b>I use the cat note skin</b> | Turn on <b>[Cat notes]</b> in <b>[Settings]</b>, and turn it off when you change skins |
| <b>FAST / SLOW differs from the game</b> | Check that the judgement type and both timing numbers match the game, then redo <b>[Sync with game]</b> |
| <b>When do I sync again?</b> | After changing the monitor, refresh rate, resolution, display mode or frame limit (including V-Sync) |
| <b>An 8B song is read as 6B</b> | This can happen when a song has no trigger or side notes. Choose <b>[8B]</b> at the top |
| <b>The game closes with an "abnormal behavior" message</b> | Close DmJudge and report it in [Issues](https://github.com/rne123/DmJudge-OBS/issues) |

## Is it safe?

- <b>It doesn't touch the game.</b> It does not read game memory or change game files. It only uses screen capture and key input.
- <b>It doesn't send your data.</b> Key input, screen images and records stay on your PC. It goes online only for setup, updates, checking the song list (<b>[Update song list]</b>), downloading chart data (<b>[Download data]</b>) or song titles (<b>[Get song titles]</b>), and when you send a message yourself in <b>[Feedback]</b> or press <b>[Send charts]</b>. That button sends only the shape of the charts you played (title, note count, density, pattern ratios), never scores, judgements or key presses.
- <b>It records game keys only</b>, and only while the game or DmJudge is the active window.
- <b>All source code is public.</b> There is no exe. The code here runs as is with official Python.

> [!IMPORTANT]
> - <b>This is a practice tool. We don't recommend using it in competitive modes such as Ladder or Versus.</b>
> - DJMAX's security program (XIGNCODE) may close the game with an "abnormal behavior" message depending on what is running on your PC. If this happens after you start DmJudge, close it and tell us in Issues.
> - This is an unofficial tool. We take no responsibility for any penalty or loss caused by using it.

<details>
<summary><b>Exactly what it uses and how</b></summary>
<br>

- It uses only two things: <b>screen capture</b>, the same way recording programs do, and <b>key input</b>, meaning which key was pressed and when.
- It goes online only <b>during setup</b> (Python and components), <b>to check for and download new versions</b>, <b>to check and update the song list</b> (<b>[Update song list]</b>), and <b>when you send a message</b> in <b>[Feedback]</b>. It only downloads files from this GitHub repository and V-ARCHIVE. Your records and settings are not sent. Feedback sends only what you typed and the DmJudge version (through Google Forms), the latest part of `error_log.txt` only if you turn on <b>[Include the error log]</b> (it contains error details, the size of the game window and, for songs that weren't read properly, the number of notes and key presses per lane), plus an image if you add one (to a Google Drive folder only the developer can see) (`dmjudge/feedback.py`).
- It checks for new versions at startup and every 5 minutes, never while you play. You can turn this off with <b>[Tell me about new versions]</b> (`dmjudge/update.py`).
- Windows hands all key input to the program for a moment. Input is dropped right away if the game is not in front (`dmjudge/keys_win.py`), and keys that are not game keys are dropped too (`on_key` in `dmjudge/session.py`). Chat and passwords are not recorded. F5 and Esc are remembered briefly only to notice a restart.
- To know whether the game is in front, it only checks that the window <b>title</b> is exactly `DJMAX RESPECT V`. It never opens or touches the game process.
- The OBS indicator uses an address that opens <b>only on your own PC</b> (`127.0.0.1`). Other PCs and the internet can't reach it.
- To read song titles, it briefly calls the Windows text recognition through <b>PowerShell</b>, only when saving records is on. The image stays on your PC.
- While the <b>replay window</b> covers the gear, only that window is left out of screen capture, so replay notes are not counted as real ones. It may also be missing from recordings during that time.
- `INSTALL.bat` only runs `install.ps1` in the same folder: it installs Python with winget if it is missing, installs components into `.venv`, and makes a shortcut. You can open it in Notepad and check.
- The `runtime` folder in the portable version holds official Python from python.org and open-source packages (numpy, opencv-python, dxcam, comtypes, pillow).

</details>

## Requirements and accuracy

| | |
|---|---|
| <b>OS</b> | Windows 10 / 11 |
| <b>Game screen</b> | Borderless Windowed, or windowed (1176×664 or larger) |
| <b>Buttons</b> | 4B, 5B, 6B, 8B |
| <b>Measurement error</b> | About 1-2 ms per note |

- Mostly tested on Korean Windows 10 at 1080p, 144 Hz. If something doesn't work on your setup, please tell us in [Issues](https://github.com/rne123/DmJudge-OBS/issues).
- Notes right at a judgement border can differ from the game. The release timing of long notes is not measured.

<details>
<summary><b>Accuracy and limits</b></summary>
<br>

- Notes are measured from screen capture, so each note has <b>about 1-2 ms of measurement error</b>. Notes right at a border such as ±41.67 ms may be FAST/SLOW differently from the game. The totals for a song are usually right.
- <b>Long note releases</b>, such as FAST from letting go early, are not measured.
- It sometimes misses a note, and leaves uncertain notes out of the statistics. The match with the game's result on <b>[Judgement line]</b> tells you how close it was.
- Results can be read in normal play, Mission, Open Match and Ladder.
- Other resolutions, refresh rates and multi-monitor setups may have problems.

</details>

## Updating

A red dot on the bell at the top right means there is a new version. Click it and press <b>[Update]</b>. Your settings and records are kept.

<details>
<summary><b>If automatic update doesn't work</b></summary>
<br>

1. Download it again: <b>[Portable](https://github.com/rne123/DmJudge-OBS/releases/latest/download/DmJudge-OBS.zip)</b> or <b>[Installer](https://github.com/rne123/DmJudge-OBS/archive/refs/heads/main.zip)</b>
2. Extract it <b>over the old folder</b>. Settings and records are kept.
3. Double-click <b>`START.bat`</b> (portable) or <b>`INSTALL.bat`</b> (installer).

</details>
