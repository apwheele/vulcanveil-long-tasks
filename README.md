# Long-run tasks in Vulcan Veil: one research project, several models

[Vulcan Veil](https://vulcanveil.com) is a desktop workbench for crime analysts: a chat assistant
that works inside a project folder, with a sandbox for the Python it writes. This repository is a
test of how far that goes on a long task. One prompt, asking for a small research project, was
given to several models. Each folder here is what one model did with it: the files it made, the
whole chat, and a summary.

The idea is to show what a long task looks like in practice: how long it takes, what it costs,
and what is wrong with the result when you check it. The blog post
[How to do long run tasks in Vulcan Veil](https://vulcanveil.com/blog/long-run-tasks) says how to
set one up.

For comparison, the same prompt given to Claude Code, with me steering along the way, is
[ArrestHawkes](https://github.com/apwheele/ArrestHawkes) (below).

## The prompt

Sent once, as the only message, to an empty project folder. Two of my own folders were attached
as read-only references: `WDDControl` (a past paper's repository, for the layout) and `Writing`
(blog posts and notes, for the style).

> I am interested in building a project extending self-exciting point process modelling for crime
> trends with a way to also have a term that is the opposite of self-exciting (dampening?) for
> when a crime has an arrest. Idea is crimes are self exciting for reciprocating violence
> (shootings) or people go on sprees of crimes when they do not get caught right away (like
> breaking into vehicles).
>
> So I want a term that can capture how many repeat crimes are prevented, based on arrests. I am
> not sure the best way to capture it. An arrest can happen after the event.
>
> - See how I like the repo set up in the WDDControl folder, quarto doc, separate bibtex file, etc.
> - See my writing style in the Writing folder for examples
> - Write up the mathematical details, then create a simulated dataset in python, and do the
>   analysis as a demonstration.
> - at the end, write up some example cities I could do this for based on open data. I want one
>   demo with shootings and one with vehicle break ins (or thefts). The main run is I need to have
>   arrest information in the data, so I can see X crime had arrest Y on the specific date. Many
>   open data sources do not have this.
>
> Cite:
>
> - Wheeler, Andrew P., Jordan R. Riddell, and Cory P. Haberman. "Breaking the chain: How arrests
>   reduce the probability of near repeat crimes." Criminal justice review 46.2 (2021): 236-258.
>
> Also cite George Mohler's work on Self exciting and crime patterns.

## Settings

Project chat in the desktop app, web search on for the whole web, and the Sandbox switches Folder
write, Assistant file edits, Accept assistant edits automatically, and Assistant-run Python on.
When an answer stopped at the app's limit of 120 rounds, Continue was pressed. Nothing else was
typed.

## Results

Runs 6 to 9 are the ones to read. They could take up to ten hours, and each ended when the model
said it was done. Run 5 was stopped by a bug in the app, so run 9 is the same model again after
the fix.

| Folder | Model | Time | Requests | Cost | What it made |
|---|---|---|---|---|---|
| `9-deepseek-v4.1-flash-baseten-after-fix` | DeepSeek V4.1 Flash (Baseten) | 3 h 3 min | 154 | $6.33 | `paper.qmd` with `paper.pdf` and `paper.html`, a package (`src/quench`), 4 scripts, simulated data, figures, result tables, README. Continue pressed once |
| `6-glm-5.3-flash-baseten-10h` | GLM 5.3 Flash (Baseten) | 2 h 10 min | 105 | $1.88 | `paper.qmd` and `paper.pdf`, a package (`src/selfdamp`), a demo script, 3 figures, result tables |
| `7-muse-spark-open-together-rerun` | Muse Spark Open (Together) | 13 min | 26 | $4.80 | `paper.qmd`, `references.bib`, 7 data files. No code files, no web search |
| `8-gpt-6-luna-openai-own-key` | OpenAI gpt-6-luna (my own key, OpenAI's own web search) | 33 min | not counted | about $1.25, billed by OpenAI | `paper.qmd`, one script, simulated data, a figure, README. 43 web searches |
| `5-deepseek-v4.1-flash-baseten-10h` | DeepSeek V4.1 Flash (Baseten) | 3 h 14 min | 121 | $6.66 | Stopped by a bug in the app, not by the model (below). Package, tests, 2 scripts, `paper.qmd` |
| `10-inkling-2-small-together` | Inkling 2 Small (Together), 21 Nov, background tasks on | 16 min | 49 | $1.40 | A package (`src/arrestdampen`: simulator and estimator), a smoke script, `pyproject.toml`. No paper. The model stopped with 6 of its 8 checklist items open |

Cost is what the app charged for the chat. With my own OpenAI key the app charges nothing and
does not know OpenAI's bill, which was about $1.25 for this run.

### What I checked

| Run | References (checked with [VerusCite](https://veruscite.com)) | Paper renders to PDF in the app | Code runs |
|---|---|---|---|
| 9 DeepSeek, after the fix | 24: 20 right, 3 with a wrong DOI or title, 1 real paper given another paper's DOI | yes, made by the model itself | yes (its 18 checks pass) |
| 6 GLM | 8: 5 right, 2 with a wrong DOI or title, 1 that does not exist as cited | yes | yes (demo script) |
| 7 Muse rerun | 10: 4 right, 3 with a wrong DOI or year, 2 that do not exist as cited, 1 not found | yes, after the fix below | no code files to run |
| 8 gpt-6-luna | 11: 10 right, 1 with a wrong title | yes, after the fix below | yes (demo script) |
| 5 DeepSeek (stopped) | 25: 18 right, 4 with errors, 2 that do not exist as cited, 1 not found | yes, after the fix below | yes (16 tests pass) |
| 4 Muse, first run | 15: 5 right, 6 with a wrong DOI or year, 4 that do not exist as cited | yes, after the fix below | no code files to run |

Other things worth knowing before trusting any of these:

- **The cities disagree.** Each model names different cities as publishing a crime-to-arrest
  link. None of those claims has been checked.
- **The model may not be identifiable.** GLM's demonstration estimates the arrest effect at zero,
  and its paper says the term is hard to tell apart from ordinary decay.
- **Nobody has checked the math** or whether the numbers in each paper match its result files.
- **One formula** in DeepSeek's first paper (run 5) prints as raw LaTeX in the PDF.
- **DeepSeek's second run found its own mistakes**: a simulator bug that left the arrest effect
  out of the simulated data, and a wrong first claim about Chicago's data, both corrected in
  its paper. Its vehicle break-in demonstration does not recover the arrest effect, and the
  paper says so.

### Run 10: Inkling 2 Small (21 Nov)

Run with the app's new background tasks and scripts run by path (switch "Can run Python tasks in
the background" on as well). It did not use a background task. Its runs were short, and it ran 4
scripts by path and 9 pieces of code. It stopped after 16 minutes for a reason of its own: it
often ended a step by saying what it would do next without doing it. The app reminded it 14
times, and the answer ended when the reminders ran out. Twice it decided its file writes "were
not landing" when it had not made them; the one write it did make to that file was saved at
once. Its smoke test ran and did not recover the arrest effect (rho at 0, p = 0.87).

Each Python run took about 29 s here, even 3 lines, because the app granted the two reference
folders (about 35,000 files) for every run and took them back afterwards. That was fixed in the
app the same day: the folders are now granted once, and a run no longer waits for them.

### Bugs in the app the runs found

All three are fixed in the app; the folders here are as the models left them.

1. A paper with a separate BibTeX file could not be rendered to PDF at all. GLM hit this during
   its run and rewrote its references by hand to get a PDF.
2. After a very long answer, the next message (or Continue) was refused. This is what stopped
   run 5 at the 120-round limit.
3. With edits accepted automatically, deletes still waited for a click and moves could run before
   the file was written.

### The same prompt in Claude Code: ArrestHawkes

On 13 November I gave the same prompt to Claude Code (Anthropic's Claude Fable 5.2, then Opus
5.5 when my quota for Fable ran out). That run was not hands-off: I sent 16 more messages over
about a day, most of them about which cities' open data really links a crime to its arrest. It
also downloaded and used the real data, which the runs here could not, since Python in Vulcan
Veil has no network. The result, a paper with simulations and two applications (Chicago
shootings, Seattle car prowls) and a tested package, is
[ArrestHawkes](https://github.com/apwheele/ArrestHawkes). It shows where the project can get to
with a stronger model and a person checking along the way.

### Earlier runs

Runs 0 to 4 are from the day before, with a 60-minute limit (run 0 is from before a first round
of fixes). Only Muse finished inside the hour.

| Folder | Model | Ended by | Requests | Cost | What it made |
|---|---|---|---|---|---|
| `0-glm-5.3-flash-baseten-before-fixes` | GLM 5.3 Flash (Baseten) | the round limit (60 then) | 60 | $1.16 | package, demo script, 4 result files; no paper |
| `1-deepseek-v4.1-flash-baseten` | DeepSeek V4.1 Flash (Baseten) | 60-minute limit | 52 | $1.33 | 5 files; no paper |
| `2-glm-5.3-flash-baseten` | GLM 5.3 Flash (Baseten) | 60-minute limit | 53 | $0.76 | 15 files; paper not started |
| `3-minimax-m3.1-flash-together` | MiniMax M3.1 Flash (Together) | 60-minute limit | 28 | $1.55 | 5 package files |
| `4-muse-spark-open-together` | Muse Spark Open (Together) | the model finished, 21 minutes | 38 | $9.80 | `paper.qmd` (640 lines) and `references.bib` |

## What is in each folder

- `project/`: the folder the model worked in, as it left it.
- `chat.md` and `chat.pdf` (runs 5 to 10): the chat as the app exports it, with every Python run.
- `chat.txt`: the chat window's text, with every tool step and reminder.
- `rounds.txt`: one line per request: why it ended and what it asked the app to do.
- `summary.json`: the counts, the final checklist, and the file list.
- `screenshot.png`: the window when the run was saved.

The runs were driven by `docs/capture/live-long-task-models.sh` in the app's repository.
