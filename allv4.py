# Combined Telethon Userbot
# Features:
# - Multi-target system (.target, .remove, .list)
# - Auto reply to targets
# - Reply spam (.rspam, .stop)
# - Normal spam (.spam, .stop)
# - Mute / unmute users (.mute, .unmute)
# - Auto react to users (.react, .unreact)
# - Auto react to own messages (.sreact, .unsreact)
# - Raid system (.raid)
# - Help command (.help)
# - Ping command (.ping)
# - List reactions (.reactlist)
# - Auto-delete commands (.autodelete on/off)

from telethon import TelegramClient, events
from telethon.errors import FloodWaitError, UsernameNotOccupiedError
from telethon.tl.functions.messages import SendReactionRequest
from telethon.tl.types import ReactionEmoji
import asyncio, json, os, random, time, datetime, sys, traceback, secrets
from pathlib import Path

API_ID = int(os.environ.get("TG_API_ID", "31157048"))
API_HASH = os.environ.get("TG_API_HASH", "ed0fea589fd64fe5985a373cb4ad9d84")

# Hosted mode: TG_SESSION is an absolute path to a .session file.
# The hosting bot guarantees this path is unique per account and already
# fully written before spawning us.
SESSION = os.environ.get("TG_SESSION", "vc_auto_volume")

# All JSON state lives here. Hosting bot sets this to the instance's data dir.
STATE_DIR = Path(os.environ.get("BOT_STATE_DIR", ".")).resolve()
STATE_DIR.mkdir(parents=True, exist_ok=True)

# Unique instance key — used for logging so we can tell instances apart.
INSTANCE_KEY = os.environ.get("BOT_INSTANCE_KEY", "standalone")

# If TG_SESSION is a bare name (standalone mode), force it inside STATE_DIR
# so it can never collide with another process's session in cwd.
if not os.path.isabs(SESSION) and not SESSION.endswith(".session"):
    SESSION = str(STATE_DIR / f"{SESSION}.session")
elif not os.path.isabs(SESSION):
    SESSION = str(STATE_DIR / Path(SESSION).name)

# Refuse to start if the session file is somehow shared with a running process.
# Telethon uses the session path as the SQLite filename; two processes on the
# same file = instant "database is locked" crash.
def _session_lock_path() -> Path:
    return Path(SESSION).with_suffix(".lock")

def _acquire_session_lock() -> None:
    lock_path = _session_lock_path()
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    except FileExistsError:
        # Check if the PID in the lock file is still alive.
        try:
            old_pid = int(lock_path.read_text().strip() or "0")
            if old_pid > 0:
                os.kill(old_pid, 0)  # raises if dead
                raise RuntimeError(
                    f"Session {SESSION} is locked by live PID {old_pid}. "
                    f"If this is stale, delete {lock_path}."
                )
        except (ValueError, ProcessLookupError, OSError):
            # Stale lock — reclaim it.
            try:
                lock_path.unlink()
            except OSError:
                pass
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)

def _release_session_lock() -> None:
    try:
        _session_lock_path().unlink(missing_ok=True)
    except OSError:
        pass

_acquire_session_lock()

import atexit
atexit.register(_release_session_lock)

from telethon import TelegramClient, events
from telethon.errors import FloodWaitError, UsernameNotOccupiedError
from telethon.tl.functions.messages import SendReactionRequest
from telethon.tl.types import ReactionEmoji

client = TelegramClient(SESSION, API_ID, API_HASH)

TARGETS_FILE    = str(STATE_DIR / "targets.json")
MUTE_FILE       = str(STATE_DIR / "muted.json")
REACT_FILE      = str(STATE_DIR / "reacts.json")
SREACT_FILE     = str(STATE_DIR / "sreact.json")
AUTODELETE_FILE = str(STATE_DIR / "autodelete.json")

targets = {}  # {chat_id: [user_id, ...]}
muted = set()
spam_tasks = {}
reply_spam_tasks = {}
raid_tasks = {}  # {chat_id: task}
react_targets = {}  # {user_id: emoji}
sreact_emoji = None  # emoji for own messages
autodelete = False  # Auto-delete commands

# Uptime tracking
START_TIME = time.time()

if os.path.exists(TARGETS_FILE):
    with open(TARGETS_FILE, "r") as f:
        loaded_targets = json.load(f)
        # New format is {chat_id: [user_id, ...]}. Old global target lists
        # are intentionally not carried over because they have no group scope.
        targets = loaded_targets if isinstance(loaded_targets, dict) else {}

if os.path.exists(MUTE_FILE):
    with open(MUTE_FILE, "r") as f:
        muted = set(json.load(f))

if os.path.exists(REACT_FILE):
    with open(REACT_FILE, "r") as f:
        react_targets = json.load(f)

if os.path.exists(SREACT_FILE):
    with open(SREACT_FILE, "r") as f:
        sreact_emoji = json.load(f)

if os.path.exists(AUTODELETE_FILE):
    with open(AUTODELETE_FILE, "r") as f:
        autodelete = json.load(f)

def save_muted():
    with open(MUTE_FILE, "w") as f:
        json.dump(list(muted), f)

def save_reacts():
    with open(REACT_FILE, "w") as f:
        json.dump(react_targets, f)

def save_sreact():
    with open(SREACT_FILE, "w") as f:
        json.dump(sreact_emoji, f)

def save_autodelete():
    with open(AUTODELETE_FILE, "w") as f:
        json.dump(autodelete, f)

def get_uptime():
    """Get bot uptime in human-readable format"""
    uptime_seconds = int(time.time() - START_TIME)
    days = uptime_seconds // 86400
    hours = (uptime_seconds % 86400) // 3600
    minutes = (uptime_seconds % 3600) // 60
    seconds = uptime_seconds % 60
    
    if days > 0:
        return f"{days}d {hours}h {minutes}m {seconds}s"
    elif hours > 0:
        return f"{hours}h {minutes}m {seconds}s"
    elif minutes > 0:
        return f"{minutes}m {seconds}s"
    else:
        return f"{seconds}s"

async def delete_command(event):
    """Delete the command message if autodelete is enabled"""
    if autodelete:
        try:
            await event.delete()
        except:
            pass

abuse_list = [
    "TERI MAA KA BHOSDA RANDI KE BACCHE",
    "TERI MAA KI CHUT MEIN LUNDA GHUSAA KE CHODUNGA MADARCHOD",
    "TERI MAA RANDI BHOSDI KE TERE KO PAIDA KARKE PAANI PIYA",
    "MADARCHOD TERI MAA KI PHUDDI FAAD KE RAKH DUNGA",
    "TERI BEHEN KI CHUT MEIN APNA LUNDA DAAL KE CHODUNGA BEHENCHOD",
    "TERI MAA KO HAR ROZ CHODTA HUN RANDI KI AULAAD",
    "TERI MAA KA BHOSDA ITNA BADA HAI KI GAADI GHUS JAYE",
    "RANDI KE BACCHE TERI MAA KI GAAND MEIN DAAL KE CHODUNGA",
    "TERI MAA RANDI TERI BEHEN RANDI PURI KAAND CHOD DALUNGA",
    "MADARCHOD BHOSDIKE TERI MAA KO PUBLIC MEIN CHODUNGA",
    "TERI MAA KI CHUT MEIN AAG LAGA KE CHODUNGA KAMINE",
    "BEHENCHOD TERI BEHEN KI PHUDDI SE PAANI NIKALTA HAI",
    "TERI MAA KA BUR FAAD KE USMEIN MUNDI DAAL DUNGA",
    "RANDI KI AULAAD TERI MAA KO DOGGY STYLE MEIN CHODUNGA",
    "TERI MAA RANDI BHOSDI TERI BEHEN KO BHI CHOD DALUNGA",
    "MADARCHOD TERI MAA KI CHUT ITNI GEELI HAI KI NADI BAN GAYI",
    "TERI BEHEN KO HAR RAAT CHODTA HUN TERI MAA KE SAAMNE",
    "BHOSDI KE TERI MAA KA BHOSDA CHAAT KE SAFED KAR DUNGA",
    "TERI MAA KO CHOD CHOD KE PREGNANT KAR DUNGA RANDI KE BACCHE",
    "MADARCHOD TERI PURI FAMILY KI CHUT FAAD DALUNGA",
    "TERI MAA KI GAAND MEIN LUND DAAL KE GHUMAAUNGA",
    "RANDI KE PUTT TERI MAA KO ROAD PE CHODUNGA",
    "TERI BEHEN KI CHUT MEIN BAAR BAAR LUNDA MAARUNGA",
    "TERI MAA RANDI KA BHOSDA ITNA CHODA HAI KI DHOL BAN GAYA",
    "MADARCHOD BHEN KE LAUDE TERI MAA KO GROUP MEIN CHODUNGA",
    "TERI MAA KI PHUDDI MEIN SARSO KA TEL DAAL KE CHODUNGA",
    "BEHENCHOD TERI BEHEN RANDI HAI USKI CHUT MEIN SAB DAALTE HAIN",
    "TERI MAA KA BHOSDA FAAD KE ANDAR SE LAAL KAR DUNGA",
    "RANDI KI AULAAD TERI MAA KO CHODTE HUE VIDEO BANAAUNGA",
    "TERI MAA RANDI TERI BEHEN CHODI TERI POORI KHANDAAN CHODI",
    "MADARCHOD TERI MAA KI CHUT MEIN JHADUNGA SAARA MAAL",
    "BHOSDIKE TERI MAA KA BUR CHAAT CHAAT KE THAK JAUNGA",
    "TERI MAA KO ANAL MEIN CHODUNGA PHIR MUH MEIN THUKUNGA",
    "RANDI KE BACCHE TERI MAA KI GAAND ITNI BADI HAI KI DO LOG BAITH SAKTE HAIN"
]

# ========== HELP COMMAND ==========
@client.on(events.NewMessage(outgoing=True, pattern=r"\.help$"))
async def help_command(event):
    await delete_command(event)
    help_text = """
<b>🤖 Userbot Commands:</b>

> <b>🎯 Target System:</b>
> <code>.target &lt;username/userid&gt; &lt;chat_id&gt;</code> - Add target for one group
> <code>.target</code> - (reply) Add target in current group
> <code>.remove &lt;username/userid&gt; &lt;chat_id&gt;</code> - Remove target from one group
> <code>.remove</code> - (reply) Remove target from current group
> <code>.list</code> - List targets with group names and IDs

> <b>🔇 Mute System:</b>
> <code>.mute</code> - (reply to user) Mute replied user
> <code>.unmute</code> - (reply to user) Unmute replied user

> <b>💬 Spam System:</b>
> <code>.spam &lt;text&gt; &lt;delay&gt;</code> - Spam in chat
> <code>.rspam &lt;text&gt; &lt;delay&gt;</code> - Reply spam to a message
> <code>.stop</code> - Stop all spam in current chat
> <code>.stopall</code> - Stop all spam in all chats

> <b>⚔️ Raid System:</b>
> <code>.raid &lt;username/userid&gt; &lt;count&gt; &lt;delay&gt;</code> - Raid a user with custom delay
> <code>.raid &lt;count&gt; &lt;delay&gt;</code> - (reply to user) Raid replied user with custom delay
> <code>.stopraid</code> - Stop raid in current chat
> <code>.stopraidall</code> - Stop all raids

> <b>❤️ Reaction System:</b>
> <code>.react &lt;username&gt; &lt;emoji&gt;</code> - React to user's messages
> <code>.react &lt;emoji&gt;</code> - (reply to user) React to their messages
> <code>.unreact</code> - (reply to user) Remove reaction
> <code>.sreact &lt;emoji&gt;</code> - React to your own messages
> <code>.unsreact</code> - Stop reacting to your own messages
> <code>.reactlist</code> - List all auto-reactions

> <b>🛡️ Auto-Delete System:</b>
> <code>.autodelete on/off</code> - Toggle auto-delete of commands

> <b>📊 Utility:</b>
> <code>.ping</code> - Check bot latency and uptime
> <code>.help</code> - Show this help message

> <b>📝 Examples:</b>
> <code>.target @username -1001234567890</code>
> <code>.remove @username -1001234567890</code>
> Run <code>.target @username</code> in a group to target only there.
> <code>.spam Hello 0.5</code>
> <code>.rspam Hi 1</code>
> <code>.raid @username 10 1.5</code>
> <code>.raid 8174944711 20 0.7</code>
> <code>.react @username ❤️</code>
> <code>.react ❤️</code> (reply to user)
> <code>.sreact 🔥</code>
"""
    await event.reply(help_text, parse_mode='html')

# ========== PING COMMAND ==========
@client.on(events.NewMessage(outgoing=True, pattern=r"\.ping$"))
async def ping_command(event):
    await delete_command(event)
    start_time = time.time()
    msg = await event.reply("🏓 Pinging...")
    end_time = time.time()
    latency = round((end_time - start_time) * 1000, 2)
    uptime = get_uptime()
    await msg.edit(f"🏓 Pong!\n⏱️ Latency: <code>{latency}ms</code>\n⏰ Uptime: <code>{uptime}</code>", parse_mode='html')

# ========== AUTO-DELETE COMMANDS ==========
@client.on(events.NewMessage(outgoing=True, pattern=r"\.autodelete (on|off)"))
async def autodelete_command(event):
    global autodelete
    status = event.pattern_match.group(1).lower()
    
    if status == "on":
        autodelete = True
        save_autodelete()
        await event.reply("✅ Auto-delete is now <b>ON</b> - Your commands will be deleted automatically.", parse_mode='html')
    else:
        autodelete = False
        save_autodelete()
        await event.reply("❌ Auto-delete is now <b>OFF</b> - Your commands will not be deleted.", parse_mode='html')
    
    await delete_command(event)

# ========== REACTION FUNCTION ==========
async def add_reaction(message, emoji):
    """Add reaction to a message"""
    try:
        # Convert emoji to ReactionEmoji object
        reaction = ReactionEmoji(emoticon=emoji)
        await client(SendReactionRequest(
            peer=await client.get_input_entity(message.chat_id),
            msg_id=message.id,
            reaction=[reaction]
        ))
        return True
    except Exception as e:
        print(f"Failed to add reaction: {e}")
        return False

# ========== TARGET COMMANDS ==========
async def resolve_user_id(target_input):
    target_input = target_input.strip()
    entity = await client.get_entity(int(target_input) if target_input.lstrip("-").isdigit() else target_input)
    return str(entity.id), entity

async def resolve_chat_id(chat_input):
    chat_id = int(chat_input)
    async for dialog in client.iter_dialogs():
        if int(dialog.id) == chat_id:
            return str(chat_id), dialog.entity
    raise ValueError(
        "Chat not found in this account's dialogs. Open/join the group first "
        "and check the full -100... chat ID."
    )

def save_targets():
    with open(TARGETS_FILE, "w") as f:
        json.dump(targets, f, indent=2)

@client.on(events.NewMessage(outgoing=True, pattern=r"\.target\s+(.+)$"))
async def add_target(event):
    await delete_command(event)
    parts = event.pattern_match.group(1).split()
    if len(parts) not in (1, 2):
        return await event.reply("Usage: .target <username/userid> <chat_id>")

    target_input = parts[0]
    chat_id = str(event.chat_id)
    if len(parts) == 2:
        try:
            chat_id, chat_entity = await resolve_chat_id(parts[1])
        except Exception as e:
            return await event.reply(f"Could not find that group/chat: {e}")
    else:
        chat_entity = await event.get_chat()

    try:
        user_id, user = await resolve_user_id(target_input)
        targets.setdefault(chat_id, [])
        if user_id not in targets[chat_id]:
            targets[chat_id].append(user_id)
            save_targets()
        group_name = getattr(chat_entity, "title", None) or getattr(chat_entity, "first_name", None) or chat_id
        await event.reply(
            f"Target added: {getattr(user, 'first_name', 'User')} ({user_id})\n"
            f"Group: {group_name}\nChat ID: {chat_id}"
        )
    except Exception as e:
        await event.reply(f"Could not resolve user '{target_input}': {e}")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.target$"))
async def add_target_by_reply(event):
    await delete_command(event)
    if not event.is_reply:
        return await event.reply("Reply to a user's message, or use .target <username/userid> <chat_id>")
    reply = await event.get_reply_message()
    if not reply.sender_id:
        return await event.reply("Could not identify that user.")
    chat_id = str(event.chat_id)
    user_id = str(reply.sender_id)
    targets.setdefault(chat_id, [])
    if user_id not in targets[chat_id]:
        targets[chat_id].append(user_id)
        save_targets()
    chat = await event.get_chat()
    group_name = getattr(chat, "title", None) or str(chat_id)
    await event.reply(f"Target added: {user_id}\nGroup: {group_name}\nChat ID: {chat_id}")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.remove\s+(.+)$"))
async def remove_target(event):
    await delete_command(event)
    parts = event.pattern_match.group(1).split()
    if len(parts) not in (1, 2):
        return await event.reply("Usage: .remove <username/userid> <chat_id>")

    target_input = parts[0]
    chat_id = str(event.chat_id)
    if len(parts) == 2:
        try:
            chat_id, _ = await resolve_chat_id(parts[1])
        except Exception as e:
            return await event.reply(f"Could not find that group/chat: {e}")

    try:
        user_id, user = await resolve_user_id(target_input)
    except Exception as e:
        return await event.reply(f"Could not resolve user '{target_input}': {e}")

    if user_id not in targets.get(chat_id, []):
        return await event.reply("That user is not targeted in the specified group.")
    targets[chat_id].remove(user_id)
    if not targets[chat_id]:
        del targets[chat_id]
    save_targets()
    name = getattr(user, "first_name", "User")
    await event.reply(f"Target removed: {name} ({user_id})\nChat ID: {chat_id}")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.remove$"))
async def remove_target_by_reply(event):
    await delete_command(event)
    if not event.is_reply:
        return await event.reply("Reply to a user's message, or use .remove <username/userid> <chat_id>")
    reply = await event.get_reply_message()
    user_id = str(reply.sender_id)
    chat_id = str(event.chat_id)
    if user_id not in targets.get(chat_id, []):
        return await event.reply("That user is not targeted in this group.")
    targets[chat_id].remove(user_id)
    if not targets[chat_id]:
        del targets[chat_id]
    save_targets()
    await event.reply(f"Target removed: {user_id}\nChat ID: {chat_id}")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.list$"))
async def list_targets(event):
    await delete_command(event)
    if not targets:
        return await event.reply("No targets added yet.")
    lines = []
    for chat_id, user_ids in targets.items():
        try:
            chat = await client.get_entity(int(chat_id))
            group_name = getattr(chat, "title", None) or getattr(chat, "first_name", None) or "Unknown chat"
        except Exception:
            group_name = "Unknown chat"
        lines.append(f"Group: {group_name} | Chat ID: {chat_id}")
        for user_id in user_ids:
            try:
                user = await client.get_entity(int(user_id))
                display = " ".join(filter(None, [
                    getattr(user, "first_name", None),
                    getattr(user, "last_name", None)
                ])) or "User"
                username = f" (@{user.username})" if getattr(user, "username", None) else ""
                lines.append(f"  - {display}{username} ({user_id})")
            except Exception:
                lines.append(f"  - User ID: {user_id}")
    await event.reply("TARGETS BY GROUP\n\n" + "\n".join(lines))

# ========== MUTE COMMANDS ==========
@client.on(events.NewMessage(outgoing=True, pattern=r"\.mute$"))
async def mute_user(event):
    await delete_command(event)
    if not event.is_reply:
        return await event.reply("⚠️ Reply to a user's message to mute them.")
    reply = await event.get_reply_message()
    muted.add(str(reply.sender_id))
    save_muted()
    await event.reply("🔇 User muted successfully.")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.unmute$"))
async def unmute_user(event):
    await delete_command(event)
    if not event.is_reply:
        return await event.reply("⚠️ Reply to a user's message to unmute them.")
    reply = await event.get_reply_message()
    muted.discard(str(reply.sender_id))
    save_muted()
    await event.reply("🔊 User unmuted successfully.")

# ========== REACTION COMMANDS ==========
@client.on(events.NewMessage(outgoing=True, pattern=r"\.react (.+)$"))
async def add_react_reply(event):
    """React to a user by replying to their message"""
    await delete_command(event)
    emoji = event.pattern_match.group(1).strip()
    
    if not event.is_reply:
        return await event.reply("⚠️ Reply to a user's message to add reaction.\nUsage: <code>.react ❤️</code> (while replying)", parse_mode='html')
    
    try:
        reply = await event.get_reply_message()
        user_id = str(reply.sender_id)
        
        react_targets[user_id] = emoji
        save_reacts()
        await event.reply(f"✅ Now reacting with {emoji} to this user's messages")
    except Exception as e:
        await event.reply(f"❌ Error: {str(e)}")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.react (.+) (.+)"))
async def add_react_username(event):
    """React to a user by username"""
    await delete_command(event)
    username = event.pattern_match.group(1).strip()
    emoji = event.pattern_match.group(2).strip()
    
    try:
        # Get user by username
        entity = await client.get_entity(username)
        user_id = str(entity.id)
        
        react_targets[user_id] = emoji
        save_reacts()
        await event.reply(f"✅ Now reacting with {emoji} to {username}'s messages")
    except Exception as e:
        await event.reply(f"❌ Error: {str(e)}")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.unreact$"))
async def remove_react_target(event):
    """Remove reaction for a user"""
    await delete_command(event)
    if not event.is_reply:
        return await event.reply("⚠️ Reply to a user to remove reaction.")
    
    reply = await event.get_reply_message()
    user_id = str(reply.sender_id)
    
    if user_id in react_targets:
        del react_targets[user_id]
        save_reacts()
        await event.reply(f"✅ Removed reaction for this user")
    else:
        await event.reply("❌ This user doesn't have a reaction set")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.sreact (.+)"))
async def set_self_react(event):
    """Set emoji to react to own messages"""
    await delete_command(event)
    global sreact_emoji
    emoji = event.pattern_match.group(1).strip()
    
    if not emoji:
        return await event.reply("❌ Please provide an emoji.\nExample: .sreact ❤️")
    
    sreact_emoji = emoji
    save_sreact()
    await event.reply(f"✅ Now reacting to your own messages with {emoji}")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.unsreact$"))
async def remove_self_react(event):
    """Remove self-reaction"""
    await delete_command(event)
    global sreact_emoji
    sreact_emoji = None
    save_sreact()
    await event.reply("✅ Stopped reacting to your own messages")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.reactlist$"))
async def list_reacts(event):
    """List all users with auto-reactions"""
    await delete_command(event)
    if not react_targets:
        return await event.reply("📭 No auto-reactions set.")
    
    txt = "\n".join([f"• User {uid}: {emoji}" for uid, emoji in react_targets.items()])
    await event.reply(f"❤️ <b>Auto-reactions:</b>\n{txt}", parse_mode='html')

# ========== RAID COMMANDS ==========
@client.on(events.NewMessage(outgoing=True, pattern=r"\.raid (.+) (\d+)(?: (.+))?$"))
async def raid_user(event):
    """Raid a user with abuse messages and custom delay"""
    await delete_command(event)
    chat_id = event.chat_id
    target_input = event.pattern_match.group(1).strip()
    count = int(event.pattern_match.group(2))
    
    # Get delay if provided, default to 0.5 seconds
    delay_str = event.pattern_match.group(3)
    delay = float(delay_str) if delay_str else 0.5
    
    if count > 100000:
        return await event.reply("❌ Maximum raid count is 100000.")
    
    if delay < 0.1:
        return await event.reply("❌ Minimum delay is 0.1 seconds to avoid flood.")
    
    if chat_id in raid_tasks:
        return await event.reply("❌ Raid already running in this chat. Use <code>.stopraid</code> to stop.", parse_mode='html')
    
    try:
        # Try to get user entity
        try:
            # Check if it's a numeric ID
            if target_input.isdigit():
                user_id = int(target_input)
                entity = await client.get_entity(user_id)
            else:
                entity = await client.get_entity(target_input)
                user_id = entity.id
        except UsernameNotOccupiedError:
            return await event.reply(f"❌ User '{target_input}' not found.")
        except ValueError:
            return await event.reply(f"❌ Invalid user ID: {target_input}")
        except Exception as e:
            return await event.reply(f"❌ Error finding user: {str(e)}")
        
        # Get user's display name
        first_name = entity.first_name or "User"
        last_name = entity.last_name or ""
        full_name = f"{first_name} {last_name}".strip()
        
        # Create clickable HTML link with full name
        mention = f"<a href='tg://user?id={user_id}'>{full_name}</a>"
        
        await event.reply(f"⚔️ Raiding {full_name} with {count} messages (delay: {delay}s)...")
        
        async def raid_loop():
            sent_count = 0
            try:
                # Send messages with custom delay
                while sent_count < count:
                    try:
                        abuse_text = random.choice(abuse_list)
                        message = f"{mention} {abuse_text}"
                        await client.send_message(chat_id, message, parse_mode='html')
                        sent_count += 1
                        await asyncio.sleep(delay)
                    except FloodWaitError as e:
                        await asyncio.sleep(e.seconds)
                    except Exception as e:
                        print(f"Raid error: {e}")
                        break
                
                # Raid complete
                if sent_count >= count:
                    await client.send_message(chat_id, f"✅ Raid completed! Sent {count} messages to {mention} (delay: {delay}s)", parse_mode='html')
            except Exception as e:
                print(f"Raid loop error: {e}")
            finally:
                # Clean up task
                if chat_id in raid_tasks:
                    del raid_tasks[chat_id]
        
        raid_tasks[chat_id] = asyncio.create_task(raid_loop())
        
    except Exception as e:
        await event.reply(f"❌ Error: {str(e)}\nMake sure the username/userid is correct.")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.raid (\d+)(?: (.+))?$"))
async def raid_reply_user(event):
    """Raid a user by replying to their message with custom delay"""
    await delete_command(event)
    chat_id = event.chat_id
    count = int(event.pattern_match.group(1))
    
    # Get delay if provided, default to 0.5 seconds
    delay_str = event.pattern_match.group(2)
    delay = float(delay_str) if delay_str else 0.5
    
    if not event.is_reply:
        return await event.reply("⚠️ Reply to a user's message or use: <code>.raid @username 10 1.5</code>", parse_mode='html')
    
    if count > 100:
        return await event.reply("❌ Maximum raid count is 100.")
    
    if delay < 0.1:
        return await event.reply("❌ Minimum delay is 0.1 seconds to avoid flood.")
    
    if chat_id in raid_tasks:
        return await event.reply("❌ Raid already running in this chat. Use <code>.stopraid</code> to stop.", parse_mode='html')
    
    try:
        reply_msg = await event.get_reply_message()
        user_id = reply_msg.sender_id
        
        # Get user info
        entity = await client.get_entity(user_id)
        first_name = entity.first_name or "User"
        last_name = entity.last_name or ""
        full_name = f"{first_name} {last_name}".strip()
        
        # Create clickable HTML link with full name
        mention = f"<a href='tg://user?id={user_id}'>{full_name}</a>"
        
        await event.reply(f"⚔️ Raiding {full_name} with {count} messages (delay: {delay}s)...")
        
        async def raid_loop():
            sent_count = 0
            try:
                while sent_count < count:
                    try:
                        abuse_text = random.choice(abuse_list)
                        message = f"{mention} {abuse_text}"
                        await client.send_message(chat_id, message, parse_mode='html')
                        sent_count += 1
                        await asyncio.sleep(delay)
                    except FloodWaitError as e:
                        await asyncio.sleep(e.seconds)
                    except Exception as e:
                        print(f"Raid error: {e}")
                        break
                
                if sent_count >= count:
                    await client.send_message(chat_id, f"✅ Raid completed! Sent {count} messages to {mention} (delay: {delay}s)", parse_mode='html')
            except Exception as e:
                print(f"Raid loop error: {e}")
            finally:
                if chat_id in raid_tasks:
                    del raid_tasks[chat_id]
        
        raid_tasks[chat_id] = asyncio.create_task(raid_loop())
        
    except Exception as e:
        await event.reply(f"❌ Error: {str(e)}")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.stopraid$"))
async def stop_raid(event):
    """Stop raid in current chat"""
    await delete_command(event)
    chat_id = event.chat_id
    
    if chat_id in raid_tasks:
        raid_tasks[chat_id].cancel()
        del raid_tasks[chat_id]
        await event.reply("✅ Raid stopped in this chat.")
    else:
        await event.reply("❌ No raid running in this chat.")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.stopraidall$"))
async def stop_all_raids(event):
    """Stop all raids"""
    await delete_command(event)
    count = len(raid_tasks)
    
    if count > 0:
        for chat_id, task in list(raid_tasks.items()):
            task.cancel()
            del raid_tasks[chat_id]
        await event.reply(f"✅ Stopped {count} raid(s) in all chats.")
    else:
        await event.reply("❌ No raids running anywhere.")

# ========== WATCHER (MAIN HANDLER) ==========
@client.on(events.NewMessage)
async def watcher(event):
    # Handle outgoing messages (your own messages)
    if event.out:
        # React to own messages if sreact is set
        if sreact_emoji:
            await add_reaction(event.message, sreact_emoji)
        return

    # Handle incoming messages (from others)
    sender_id = str(event.sender_id)
    
    # Mute check
    if sender_id in muted:
        try:
            await event.delete()
        except:
            pass
        return

    # Group-scoped target auto-reply. A target in one group is ignored
    # in every other group. Keep the response neutral rather than abusive.
    chat_targets = targets.get(str(event.chat_id), [])
    if sender_id in chat_targets:
        try:
            await event.reply(random.choice(abuse_list))
        except Exception as e:
            print(f"Target auto-reply error: {e}")
    
    # React to target's messages
    if sender_id in react_targets:
        await add_reaction(event.message, react_targets[sender_id])

# ========== SPAM COMMANDS ==========
@client.on(events.NewMessage(outgoing=True, pattern=r"\.spam (.+)"))
async def spam_handler(event):
    """Normal spam without replying to anyone"""
    await delete_command(event)
    chat_id = event.chat_id
    
    args = event.pattern_match.group(1).rsplit(" ", 1)
    
    if len(args) != 2:
        return await event.reply(
            "⚠️ Usage:\n<code>.spam &lt;text&gt; &lt;delay&gt;</code>\nExample: <code>.spam Hello 0.5</code>",
            parse_mode='html'
        )
    
    text = args[0]
    
    try:
        delay = float(args[1])
    except ValueError:
        return await event.reply(
            "❌ Invalid delay.\nExample: <code>.spam Hello 1</code>",
            parse_mode='html'
        )
    
    if chat_id in spam_tasks:
        return await event.reply("❌ Spam already running in this chat. Use <code>.stop</code> to stop.", parse_mode='html')
    
    async def spam_loop():
        while True:
            try:
                await client.send_message(chat_id, text)
                await asyncio.sleep(delay)
            except FloodWaitError as e:
                await asyncio.sleep(e.seconds)
            except Exception as e:
                print(f"Spam error: {e}")
                break
    
    spam_tasks[chat_id] = asyncio.create_task(spam_loop())
    await event.reply(f"✅ Spam started ({delay}s delay)\nText: <code>{text}</code>", parse_mode='html')

@client.on(events.NewMessage(outgoing=True, pattern=r"\.rspam (.+)"))
async def reply_spam_handler(event):
    """Reply spam to a specific message"""
    await delete_command(event)
    chat_id = event.chat_id
    
    if not event.is_reply:
        return await event.reply(
            "⚠️ Reply to a message and use:\n<code>.rspam &lt;text&gt; &lt;delay&gt;</code>\nExample: <code>.rspam Hello 0.5</code>",
            parse_mode='html'
        )
    
    args = event.pattern_match.group(1).rsplit(" ", 1)
    
    if len(args) != 2:
        return await event.reply(
            "⚠️ Usage:\n<code>.rspam &lt;text&gt; &lt;delay&gt;</code>\nExample: <code>.rspam Hello 0.5</code>",
            parse_mode='html'
        )
    
    text = args[0]
    
    try:
        delay = float(args[1])
    except ValueError:
        return await event.reply(
            "❌ Invalid delay.\nExample: <code>.rspam Hello 1</code>",
            parse_mode='html'
        )
    
    reply_msg = await event.get_reply_message()
    reply_id = reply_msg.id
    
    if chat_id in reply_spam_tasks:
        return await event.reply("❌ Reply spam already running in this chat. Use <code>.stop</code> to stop.", parse_mode='html')
    
    async def reply_spam_loop():
        while True:
            try:
                await client.send_message(
                    chat_id,
                    text,
                    reply_to=reply_id
                )
                await asyncio.sleep(delay)
            except FloodWaitError as e:
                await asyncio.sleep(e.seconds)
            except Exception as e:
                print(f"Reply spam error: {e}")
                break
    
    reply_spam_tasks[chat_id] = asyncio.create_task(reply_spam_loop())
    await event.reply(f"✅ Reply spam started ({delay}s delay)\nText: <code>{text}</code>", parse_mode='html')

@client.on(events.NewMessage(outgoing=True, pattern=r"\.stop$"))
async def stop_spam(event):
    """Stop all spam in the current chat"""
    await delete_command(event)
    chat_id = event.chat_id
    stopped = False
    
    # Stop normal spam
    if chat_id in spam_tasks:
        spam_tasks[chat_id].cancel()
        del spam_tasks[chat_id]
        stopped = True
    
    # Stop reply spam
    if chat_id in reply_spam_tasks:
        reply_spam_tasks[chat_id].cancel()
        del reply_spam_tasks[chat_id]
        stopped = True
    
    # Stop raid
    if chat_id in raid_tasks:
        raid_tasks[chat_id].cancel()
        del raid_tasks[chat_id]
        stopped = True
    
    if stopped:
        await event.reply("✅ Stopped all spam/raid in this chat.")
    else:
        await event.reply("❌ No spam/raid running in this chat.")

@client.on(events.NewMessage(outgoing=True, pattern=r"\.stopall$"))
async def stop_all_spam(event):
    """Stop all spam in all chats"""
    await delete_command(event)
    stopped_count = 0
    
    # Stop all normal spam
    for chat_id, task in list(spam_tasks.items()):
        task.cancel()
        del spam_tasks[chat_id]
        stopped_count += 1
    
    # Stop all reply spam
    for chat_id, task in list(reply_spam_tasks.items()):
        task.cancel()
        del reply_spam_tasks[chat_id]
        stopped_count += 1
    
    # Stop all raids
    for chat_id, task in list(raid_tasks.items()):
        task.cancel()
        del raid_tasks[chat_id]
        stopped_count += 1
    
    if stopped_count > 0:
        await event.reply(f"✅ Stopped {stopped_count} tasks in all chats.")
    else:
        await event.reply("❌ No tasks running anywhere.")

client.start()
client.run_until_disconnected()