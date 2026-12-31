# weewx-watcher

Watcher looks after your [WeeWX](https://weewx.com) weather station and tells you when:

- **WeeWX or an extension has a newer version**, with the command to update it
- **something keeps failing**, such as an upload that no longer works (optional)
- **a sensor goes quiet**, and when it is back (optional)

It writes to the WeeWX log and can send you messages by Telegram, email, ntfy, Discord or a webhook, which
also works with Home Assistant. A message looks like this:

    1 WeeWX update available

    windy 0.7 → 0.8
    Upload weather data to Windy
    Project page: https://github.com/matthewwall/weewx-windy
    sudo weectl extension install https://github.com/matthewwall/weewx-windy/archive/HEAD.zip

    Nothing has been changed. An update replaces the extension’s files, including any changes of your own. Restart WeeWX afterwards:
    sudo systemctl restart weewx

Watcher never installs or updates anything itself.

**Contents:** [Why](#why) · [Install](#install) · [Messages](#messages) · [Errors](#errors) · [Quiet sensors](#quiet-sensors) ·
[Options](#options) · [Privacy](#privacy) · [Problems](#problems) · [How it decides](#how-it-decides) ·
[For authors](#for-extension-authors)

## Why

AI is making it quicker and easier to find and attack weaknesses in software, so keeping everything up to
date matters more than it used to. That includes WeeWX extensions, but nothing tells you when one has a
newer version. Some extensions and skins are also updated often, and it is easy to miss a new version.

If an author publishes release notes on GitHub, the message shows the start of them. It also says so when
the notes of any version you have missed mention security, and if it cannot read them it looks again the
next day. Watcher only repeats what the author wrote: it does not look for weaknesses itself, and not every
author says when an update fixes one.

## Install

You need WeeWX 5 and Python 3.7 or later. There is nothing else to install.

1. Install the extension and restart WeeWX:

       sudo weectl extension install https://github.com/Thoreman/weewx-watcher/archive/HEAD.zip
       sudo systemctl restart weewx

2. See what is out of date now:

       sudo python3 /etc/weewx/bin/user/watcher.py

3. Choose how to get messages, for example with ntfy:

       sudo python3 /etc/weewx/bin/user/watcher.py --setup ntfy

After that it checks once a week in the background. The first check runs with the next archive record.

**If you installed WeeWX with pip**, leave out `sudo` for the `weectl` and `python3` commands, activate
WeeWX's environment first, and use `~/weewx-data/bin/user/watcher.py` as the path.

**To update Watcher**, run the same two commands as in step 1. Your settings are kept. Watcher tells you about
its own new versions too.

**To remove it:**

    sudo weectl extension uninstall watcher
    sudo systemctl restart weewx

WeeWX may leave a `[Watcher]` section in `weewx.conf`, which you can delete. Also delete the `watcher*.json`
files from your database folder (usually `/var/lib/weewx`), as they can hold passwords.

## Messages

Run `--setup` with one of these names. It asks for what it needs, sends a test message, and saves the
settings only if that was accepted.

| Name | What you need |
|---|---|
| `telegram` | The Telegram app. It walks you through making a bot. |
| `email` | Your provider's details for sending. Gmail needs an app password. |
| `ntfy` | The free [ntfy](https://ntfy.sh) app, without an account, or a server of your own. |
| `discord` | A webhook address from a channel you manage. |
| `webhook` | Any address that takes JSON with a `title` and a `message`. |

You can set up several, and each gets every message. If one cannot be reached, only that one is tried
again, for up to three days. To test them all:

    sudo python3 /etc/weewx/bin/user/watcher.py --test

To stop one, delete its file, such as `watcher-ntfy.json`, from your database folder.

For updates you get one message for each new version, one reminder if you leave it for a month
(`remind_days`), and one warning if something cannot be reached for three weeks. Extensions that are
switched off are included, as their old code is still on your system.

**ntfy.sh** is a public server: anyone who knows the topic's name can read the messages. Keep the random
name that Watcher suggests.

**Home Assistant:** make an automation with a webhook trigger and give its address,
`http://<home assistant>:8123/api/webhook/<id>`, to `--setup webhook`. In its actions, use
`{{ trigger.json.title }}` and `{{ trigger.json.message }}`. Home Assistant accepts messages for a wrong id
without saying so, so check that the test message arrives.

## GitHub token

Optional. GitHub allows 60 requests an hour from one internet address, shared by everything behind it, and
Watcher uses at least one for each extension. With a token it allows 5000.

Make one just for Watcher, so that you can remove it without affecting anything else. You need a free GitHub
account.

1. Open [New fine-grained personal access token](https://github.com/settings/personal-access-tokens/new). It is
   also in GitHub's Settings, under Developer settings, Personal access tokens, Fine-grained tokens.
2. Give it a name you will recognise, such as `weewx-watcher`, and choose when it expires.
3. Under **Repository access**, choose **Public repositories**. Add nothing under **Permissions**. The token can
   then only read what is already public, and cannot change anything.
4. Click **Generate token** and copy it, as GitHub shows it only once.
5. Paste it when this asks for it. It is not shown, and is saved only if GitHub accepts it:

       sudo python3 /etc/weewx/bin/user/watcher.py --setup github

There is no need to restart WeeWX. If the token expires, Watcher says so in the log and goes on without it.
Make a new one and run the same command again. To stop using it, delete `watcher-github.json` from your
database folder, and the token itself on GitHub.

## Errors

Off by default. To get the errors that WeeWX and your extensions log, set up messages, set `enable = true`
under `[[errors]]` in `weewx.conf`, and restart WeeWX.

    WeeWX errors

    windy (12 times in the last day)
    Windy: Failed to publish record: timed out

- An error is sent once it has happened ten times within a day (`after`), so a brief failed download stays
  quiet. While it goes on you get one message a day, with a count.
- A serious error, such as one that stops WeeWX, is sent straight away if possible, but WeeWX may be gone
  before it is. This cannot replace something outside WeeWX that watches whether it is running.
- `ignore` takes parts of messages, or names from the log such as `user.windy`, separated by commas.
- Only errors count, not warnings, and only those logged after Watcher has started.

## Quiet sensors

Off by default. Set `enable = true` under `[[sensors]]` in `weewx.conf` and restart WeeWX. You get one message
when a sensor has sent nothing for an hour (`quiet_minutes`) and one when it is back. If no weather data
arrives at all, you get one message about the whole station. Both are also in the log, with or without
messages.

- There is nothing to list. It watches what your station has reported regularly in the past week, by
  WeeWX's standard names, and writes to the log what that is. A new sensor joins after a day.
- Calculated values are left out, and so is wind direction, which is empty when it is calm.
  `ignore` leaves out more, and `also` adds sensors with names of their own.
- It notices missing readings only. Some stations repeat the last value, or send zero, for a lost sensor.
- Tested on real data from an Ecowitt station. For others it has only been tested with made-up data.

This is a small part of what [weewx-watchdog](https://github.com/dshanske/weewx-watchdog) does. Use that for
low batteries, stuck values, backup sensors or a heartbeat.

## Options

These are in `weewx.conf`. Restart WeeWX after a change.

    [Watcher]
        enable = true
        # days between checks, at least 1
        interval_days = 7
        # one reminder about an update you left, 0 for none
        remind_days = 30
        # extensions to leave out, and files copied in by hand
        ignore = name, another name, my_file.py
        [[errors]]
            enable = false
            # how often within a day before you are told
            after = 10
            ignore = part of a message, user.windy
        [[sensors]]
            enable = false
            quiet_minutes = 60
            ignore = extraTemp3
            also = my_sensor
            [[[minutes]]]
                # longer for one that reports now and then
                soilMoist1 = 180
        [[extensions]]
            # where an extension is published, if Watcher does not know
            my-extension = github:owner/repository
            # in a folder of something larger, which has versions of its own
            another = github:owner/repository/folder
            other = zip:https://example.org/other.zip
        [[notes]]
            # shown instead of the command, so that you do not overwrite your own changes
            my-extension = I changed this one by hand

An update replaces an extension's files, including any changes of your own. Add a note for each extension
you have changed.

## Privacy

- Watcher contacts GitHub, the site of any `zip:` address, and what you set up for messages. Nothing about
  your station goes to GitHub.
- A GitHub token is sent to `api.github.com` only.
- Passwords, tokens and addresses for messages are in private files in your database folder, not in `weewx.conf`,
  so they do not go along when you share that file.
- An email password is never sent to another computer without encryption.
- In error messages, passwords and keys from `weewx.conf`, and all of a web address after the site's name,
  are left out. Other text is sent as it was logged, so an extension that logs something private in its own
  way can still reveal it in a message.

## Problems

| What you see | What to do |
|---|---|
| `Could not check: ..., not known where it is published` | Add it under `[[extensions]]`, or to `ignore`. |
| `Nothing is set up, or it needs sudo to read` | Run the command with `sudo`, or run `--setup` first. |
| `too many requests for now` | Wait an hour, or use a [GitHub token](#github-token). |
| No messages | Run `--test`, then look for `watcher` in the WeeWX log. |
| Too many messages about one error | Add part of its text to `ignore` under `[[errors]]`. |
| Messages about a sensor that often drops out | Give it longer under `[[[minutes]]]`. |

To see what Watcher logged, on most systems:

    sudo journalctl -u weewx | grep watcher

## How it decides

- The commands suit how WeeWX was installed: `apt`, `dnf`, `yum` or `zypper` for a package, or pip in WeeWX's
  own environment. If it does not know how WeeWX is restarted on your system, it just says to restart it.
  In a container such as Docker it says to use a newer image. Not yet tried on a Mac.
- It finds where an extension is published from, in order: your `[[extensions]]`, the extension's own
  `UPDATE_SOURCE`, the list built into Watcher, and a GitHub link in its installer if there is only one.
  The built-in list covers WeeWX and 96 extensions.
- Files copied into `bin/user` by hand are listed, as WeeWX has no record of them.
  Add those you know about to `ignore`, with or without `.py`.
- Installers are read as text, never run.
- The latest version is the highest release or tag on GitHub. If there are no releases, the version in
  the repository's `install.py` counts too. Test versions (beta, rc) are ignored, unless there is nothing else.
- For an extension in a folder of a larger repository, the version is the one in that folder's `install.py`, as
  of the repository's latest release. Without releases it looks at the highest tag, and without tags, or if the
  folder is not there yet, at the newest code.
- If it cannot find out, it says so rather than guessing. That includes authors who publish a new version
  but forget to raise the number in the installer, as WeeWX then records the old one.

## For extension authors

Say where your extension is published with one line in its `install.py`, and Watcher will use it:

    UPDATE_SOURCE = 'github:owner/repository'

## Licence

GPLv3, see [LICENSE](LICENSE).
