---
name: transcribe
description: Turn a recording, or the machine transcript of one, into a polished mirror of what was said — written to a file, where one is named or the knowledge base declares a slot for such transcripts, and otherwise into the reply, where a recording of the user alone stands as their message — invoke whenever the user hands over a recording, typed command or not
---

1. **Prime the vocabulary.** Read any home the caller or the user names with the recording before the recording itself, so its names and terms are in mind as you hear or correct what was said. A file name is no such naming: a recorder often names a recording after where it was made.

2. **Get the words.** Where you can hear audio, read the recording directly. Where your host gives you a recording one window of time at a time, take its length first from a tool that measures it, or failing one from the user, and plan the windows to cover that length and end with it: windows planned on a length you judged ask for audio past the end, which fails each time it is asked for, or stop short of it, which nothing reports. Where you cannot hear audio, run `transcribe.sh` beside this file over the recording, in the background where a long recording would outlast the host's time limit for a command, and read the transcript it names; where it reports whisper.cpp, its model or ffmpeg missing, pass on what it says to install. A machine transcript handed over in place of a recording is read as it is.

3. **Mirror what was said.**
   - Fix transcription errors against the names and terms the knowledge base uses
   - Unless the recording is of the user alone, open each turn with its speaker's label, `**Name:**`, by the name a caller gives or the knowledge base uses, attributed by voice where you hear it and otherwise by what is said, and mark a turn nothing attributes `Unclear`. A voice in the background takes no part
   - Make small fixes to grammar and punctuation, and trim stutters, false starts and excess filler. Keep each speaker's words, order and colour: never summarise or paraphrase

4. **Deliver it** where a caller or the user says, and otherwise:
   - **To a file**, where the recording is not of the user alone and a slot the knowledge base declares admits its transcript. Place and name the file as the transcripts already in that slot are, and ask before writing where its name is taken or the slot shows no place for it
   - **Into the reply**, as a blockquote, wherever else. A recording of the user alone, handed over with no other instruction, is their message: a rule beneath the mirror, then the answer to it

   A file is Markdown opening with a title for the conversation and its date where known, and no preamble. The reply that follows one says where it went, how many turns it left `Unclear` and each name or term it guessed, and quotes nothing from it.
