# Wall Dribble Coach

Trains one move: the wall air dribble. You play offline, a page on your second screen replays each attempt in 3D and gives you **one** thing to fix.

It splits the move into five steps: clean touch on the wall, catch up fast, get under the ball, aim at the goal, carry it.

**This is an early version (0.5), Windows only.** The targets come from 119 attempts by a Champion player (68 goals), checked against about 400 attempts by a Platinum player. One good player is not everyone, so more attempts from people who can already do the move are very welcome.

### How it judges

- **Steps 1 to 5** teach the clean technique, one thing at a time.
- **Full move** looks at the whole attempt. A flaw only counts if you didn't recover from it, and the verdict names the mistake that cost you the ball. A touch that brings the ball back towards the goal is shown as a correction. The tool can see that it worked, not whether you meant it.
- **Full move also starts from what the ball did**: goal, how many metres short, wide or over the bar. It then looks for the cause, including your boost: how much you had when you jumped, and when it ran out.
- Only the ball and your car are taken into account. There is no defender, so a play that would beat one is not recognised.

## Install

1. Install [Python 3.11 or newer](https://www.python.org/downloads/).
2. Install RLBot v5 from [rlbot.org](https://rlbot.org).
3. Run `install.bat`. It creates a private Python environment in this folder and installs the RLBot library.
4. Optional: `demo.bat` shows the page with simulated attempts, without the game.

## Train

1. Close Rocket League, then run `start.bat`. RLBot opens the game **without Easy Anti-Cheat** and starts an offline match where you are alone.
2. A page opens at `http://127.0.0.1:8491`. Put it on your second screen and press **Start training**.
3. Already good at this move? Click **Full move** to skip the steps.
4. When a verdict is wrong, press **F8** in game (two beeps confirm). You can pick a controller button instead at the bottom of the page.

Set the game to 120 FPS or more. To play online again, close the game and launch it normally from Epic or Steam, so that Easy Anti-Cheat runs.

It does not work online, and it can't: it needs an offline RLBot match.

## Share your attempts

1. In **Saved attempts**, answer "Is this verdict right?" on as many attempts as you can. A wrong verdict is as useful as a right one.
2. Pick your rank at the bottom of the page and click **Export attempts**.
3. Open an issue on the GitHub page of this project and drop the zip from the `exports` folder into it. Issues are public. If you prefer a private message, that works too.

What the zip holds: positions, speeds, rotation, boost and your inputs during each attempt, the verdict, your opinion of it, and your rank. It leaves out your name, account, dates and times. It is plain JSON, so you can open it and check. **The tool never uploads anything.**

## If something goes wrong

- *RLBot v5 isn't installed*: redo step 2. Some antivirus programs block `RLBotServer.exe`.
- *The match doesn't start*: close Rocket League completely and click **Relaunch**.
- *Nothing is judged in free play*: an attempt only counts if you leave the wall right after touching the ball.

## Files

| File | What it does |
|---|---|
| `analysis.py` | Detects and judges attempts. No dependencies, no connection to the game. |
| `coach.py` | Reads the match through RLBot, places car and ball, serves the local page. |
| `buttons.py` | Reads the "wrong call" key while the game has focus. Only the key you picked is watched. |
| `interface.html`, `review.js` | The page and the 3D replay. |
| `thresholds.json` | Every target. Change them if you disagree. |

Written with the help of an AI assistant (Claude). Not affiliated with Psyonix or Epic Games.

MIT licence. Uses [RLBot](https://rlbot.org) and [three.js](https://threejs.org) (MIT, see `three-LICENSE.txt`).
