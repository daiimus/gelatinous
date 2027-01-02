r"""
Evennia settings file.

The available options are found in the default settings file found
here:

https://www.evennia.com/docs/latest/Setup/Settings-Default.html

Remember:

Don't copy more from the default file than you actually intend to
change; this will make sure that you don't overload upstream updates
unnecessarily.

When changing a setting requiring a file system path (like
path/to/actual/file.py), use GAME_DIR and EVENNIA_DIR to reference
your game folder and the Evennia library folders respectively. Python
paths (path.to.module) should be given relative to the game's root
folder (typeclasses.foo) whereas paths within the Evennia library
needs to be given explicitly (evennia.foo).

If you want to share your game dir, including its settings, you can
put secret game- or server-specific settings in secret_settings.py.

"""

# Use the defaults from Evennia unless explicitly overridden
from evennia.settings_default import *

######################################################################
# Custom Django Apps
######################################################################

# Register the ``world`` package as a Django app so that its models
# (e.g. KeywordEvent) are picked up by the ORM and admin interface.
INSTALLED_APPS = INSTALLED_APPS + ["world"]  # type: ignore[name-defined]

######################################################################
# Security Middleware
######################################################################

# Prepend Django's SecurityMiddleware (must be near top of chain) and
# append XFrameOptionsMiddleware + our custom CSP middleware.
MIDDLEWARE = [
    # top of stack = last word on the response: strips the session cookie
    # SharedLoginMiddleware mints on every request from the root icon
    # paths, or Cloudflare refuses to edge-cache them (see the module)
    "web.utils.icon_middleware.CookieFreeIconMiddleware",
    "django.middleware.security.SecurityMiddleware",
] + MIDDLEWARE + [
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "web.utils.security_middleware.ContentSecurityPolicyMiddleware",
]

# X-Frame-Options: SAMEORIGIN prevents clickjacking.
# The header_only view is exempted via @xframe_options_exempt since
# it's designed to be embedded in a Discourse iframe.
X_FRAME_OPTIONS = "SAMEORIGIN"

######################################################################
# Evennia base server config
######################################################################

# This is the name of your game. Make it catchy!
SERVERNAME = "Gelatinous Monster"
# Short one-sentence blurb describing your game. Shown under the title
# on the website and could be used in online listings of your game etc.
GAME_SLOGAN = "An abomination to behold"
# The url address to your server, like mymudgame.com. This should be the publicly
# visible location. This is used e.g. on the web site to show how you connect to the
# game over telnet. Default is localhost (only on your machine).
SERVER_HOSTNAME = "localhost"  # Override in secret_settings.py for production
# Lockdown mode will cut off the game from any external connections
# and only allow connections from localhost. Requires a cold reboot.
LOCKDOWN_MODE = False
# Allow new account registration via the website and the `create` command
# (October 18, 2025: Enabled for Cloudflare Turnstile integration testing)
NEW_ACCOUNT_REGISTRATION_ENABLED = True
# Activate telnet service
TELNET_ENABLED = True
# A list of ports the Evennia telnet server listens on Can be one or many.
TELNET_PORTS = [23]
# This is a security setting protecting against host poisoning
# attacks.  It defaults to allowing all. In production, make
# sure to change this to your actual host addresses/IPs.
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]  # Override in secret_settings.py for production
# This is a security setting protecting against DJANGO CSRF attacks
CSRF_TRUSTED_ORIGINS = ['http://localhost:4001']  # Override in secret_settings.py for production
# Start the evennia webclient. This requires the webserver to be running and
# offers the fallback ajax-based webclient backbone for browsers not supporting
# the websocket one.
WEBCLIENT_ENABLED = True

# Use secure websocket - override in secret_settings.py for production
WEBSOCKET_CLIENT_URL = "wss://localhost/ws"

# Custom WebSocket protocol handler that speaks GMCP wire format when the
# client negotiates the gmcp.mudstandards.org subprotocol, and falls back
# to standard Evennia JSON protocol for browser webclient connections.
WEBSOCKET_PROTOCOL_CLASS = "server.conf.gmcp_websocket.GmcpWebSocketClient"

# The Server's side of a connection. The game's class sends a line to the
# client without the facts the line carries for NPCs and fixtures (#4028).
# The Server reads this, so a reload brings it in; the Portal does not.
SERVER_SESSION_CLASS = "server.conf.serversession.ServerSession"

# Default exit typeclass
DEFAULT_EXIT_TYPECLASS = "typeclasses.exits.Exit"

######################################################################
# Account and Character Management
######################################################################

# Set multisession mode to 1: Account-based login with single character
# This enables proper account/character separation for resleeving mechanics
# Mode 1: Login with account (email), then select/create character
MULTISESSION_MODE = 1

# Enable auto-puppeting for seamless login experience
# Characters will be created/managed through resleeving system
AUTO_CREATE_CHARACTER_WITH_ACCOUNT = False  # We'll handle this custom
AUTO_PUPPET_ON_LOGIN = False  # Let at_post_login handle character selection/creation

# Default starting location for new characters
# Override in secret_settings.py for your specific deployment
# If not set, defaults to Limbo (#2)
# START_LOCATION = "#2"  # Example: set to your spawn room

# Use our custom email-based login system
CMDSET_UNLOGGEDIN = "commands.unloggedin_email.UnloggedinEmailCmdSet"
CONNECTION_SCREEN_MODULE = "server.conf.connection_screens"

######################################################################
# Django web features
######################################################################

# Configure authentication backends for email-only login
AUTHENTICATION_BACKENDS = [
    "web.utils.auth_backends.EmailAuthenticationBackend",  # Email-based login only
]

######################################################################
# Cloudflare Turnstile Configuration
######################################################################

# Cloudflare Turnstile keys for CAPTCHA verification
# Get your keys from: https://dash.cloudflare.com/?to=/:account/turnstile
# NOTE: These should be moved to secret_settings.py in production
TURNSTILE_SITE_KEY = ""  # Public site key (visible in HTML)
TURNSTILE_SECRET_KEY = ""  # Secret key (server-side only)

######################################################################
# Discourse SSO (DiscourseConnect) Configuration
######################################################################

# Discourse forum URL
DISCOURSE_URL = ""  # e.g., "https://forum.gel.monster"

# SSO secret key - MUST match the discourse_connect_secret in Discourse settings
# Generate a random secret with: python -c "import secrets; print(secrets.token_urlsafe(32))"
# NOTE: This should be set in secret_settings.py in production
DISCOURSE_SSO_SECRET = ""

######################################################################
# Django debug / error handling
######################################################################

# While DEBUG is False, show a regular server error page on the web
# stuff, email the traceback to the people in the ADMINS tuple
# below. If True, show a detailed traceback for the web
# browser to display. Note however that this will leak memory when
# active, so make sure to turn it off for a production server!
DEBUG = False

######################################################################
# Combat audit logging
######################################################################

# Rotation size for all logger.log_file()-based logs — most
# importantly server/logs/combat_audit.log (Evennia's 1MB default
# rotated six times on day one; investigations want history in one
# file).  Shared with channel logs; rotated generations have no
# count cap, so this changes granularity, not total disk use.
CHANNEL_LOG_ROTATE_SIZE = 10_000_000  # 10MB

# Combat diagnostics always go to server/logs/combat_audit.log
# (async file writes — see world/combat/debug.py).  Set this True to
# additionally broadcast them live to the Splattercast channel for
# in-game debugging sessions.  Keep False in production: the live
# broadcast renders and sends every diagnostic to channel listeners.
SPLATTERCAST_LIVE = False

######################################################################
# Logging Configuration
######################################################################

import os as _os

# Django LOGGING dict for the web layer (SSO, character views, API, etc.)
# Evennia's core server/portal logs use Twisted's logging system and are
# unaffected by this configuration.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "brief": {
            "()": "django.utils.log.ServerFormatter",
            "format": "{levelname} {name} {message}",
            "style": "{",
        },
        "verbose": {
            "format": "{asctime} {levelname} {name} {module}.{funcName}:{lineno} {message}",
            "style": "{",
            "datefmt": "%Y-%m-%d %H:%M:%S",
        },
    },
    "handlers": {
        "django_file": {
            "level": "INFO",
            "class": "logging.handlers.RotatingFileHandler",
            "filename": _os.path.join(GAME_DIR, "server", "logs", "django.log"),
            "maxBytes": 5 * 1024 * 1024,  # 5 MB
            "backupCount": 3,
            "formatter": "verbose",
        },
        "console": {
            "level": "WARNING",
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "loggers": {
        # Django framework logs
        "django": {
            "handlers": ["django_file"],
            "level": "INFO",
            "propagate": False,
        },
        # Django request handling (4xx/5xx errors)
        "django.request": {
            "handlers": ["django_file", "console"],
            "level": "WARNING",
            "propagate": False,
        },
        # Game web views (SSO, character API, etc.)
        "web": {
            "handlers": ["django_file", "console"],
            "level": "INFO",
            "propagate": False,
        },
        # Evennia's own Python logging (some modules use stdlib logging)
        "evennia": {
            "handlers": ["django_file"],
            "level": "INFO",
            "propagate": False,
        },
    },
}

######################################################################
# LLM Gamemaster sidecar (LLM_GAMEMASTER_SPEC, #705/#707)
######################################################################
# Master switch for LLM-driven NPC dialogue. OFF by default here; flip it on in
# secret_settings.py on a deployment where an inference backend is running. The
# per-NPC ``db.llm_driven`` flag is the second gate.
#
# Backend-agnostic: the game speaks the standard OpenAI Chat Completions protocol,
# so LLM_GM_URL can point at ANY compatible endpoint — our MLX sidecar,
# mlx_lm.server, Ollama, llama.cpp, vLLM, LM Studio, or a cloud API. From inside
# the game container a host-native backend is reached via host.docker.internal
# (a 127.0.0.1 URL would mean the container itself). Set LLM_GM_API_KEY for cloud
# providers (sent as a Bearer token); leave blank for local servers.
LLM_GM_ENABLED = False
# The civic lane (dispatch console's answering voice; kiosks/files later):
# a SECOND OpenAI-compatible endpoint. Off by default; the deterministic
# template dispatcher is the floor either way.
CIVIC_LLM_ENABLED = False
CIVIC_LLM_URL = "http://host.docker.internal:8766/v1/chat/completions"
CIVIC_LLM_TIMEOUT = 6   # seconds; the civic lane's request timeout
LLM_GM_URL = "http://host.docker.internal:8765/v1/chat/completions"
LLM_GM_MODEL = ""          # backend-specific model id; blank lets local servers default
LLM_GM_API_KEY = ""        # Bearer token for cloud backends; blank for local
LLM_GM_TIMEOUT = 120       # seconds; per-round budget. Measured 58.5s/round for a
                          # trivial reply 2026-07-13 (box under load, ~3.5x the warm
                          # 17s assumption) — 60s was bumping the cliff and turns were
                          # ReadTimeout-failing; 120 lets slow-but-valid turns land
                          # (user: '30s or more on flip is fine'). The sidecar is always under
                           # load (~30s/gen, spikes higher); 60 rescues slow-but-valid
                           # turns from the curt fallback, and at MUD RP pace (30-60s
                           # a turn) the wait still lands inside the natural beat.
LLM_GM_MAX_TOKENS = 220    # a turn = a line + an action + a thought; headroom so
                           # the 3rd channel doesn't truncate (was 120 for 2 fields)
LLM_GM_DECISION_LOG = False  # opt-in tuning log: raw model output beside the final
                           # rendered text (server/logs/llm_decisions.log). Flip on
                           # in secret_settings.py while dialing a model in.

######################################################################
# Director (world simulation)
######################################################################

# The director heartbeat (patrol beats + security-complement respawn) as a
# GLOBAL_SCRIPTS entry — Evennia's canonical always-on-script mechanism:
# the server creates it, starts it, and keeps it alive at every boot.
# (Hand-created script rows from an external `evennia shell` never get
# their repeat timer armed by the running server — learned 2026-07-02.)
GLOBAL_SCRIPTS = {
    "director_routines": {
        "typeclass": "world.director.routines.DirectorRoutineScript",
        "interval": 45,
        "persistent": True,
        "desc": "Director heartbeat: patrol beats + complement respawn.",
    },
    "souls_heartbeat": {
        "typeclass": "world.souls.engine.SoulsHeartbeat",
        "interval": 30,
        "persistent": True,
        "desc": "Souls engine: need decay + LOD-scaled thinking.",
    },
}
LLM_GM_TEMPERATURE = 0.8   # characterful but coherent

# Daily cap on @bug reports per account (commands/CmdBug.py). Declared
# here so the number has ONE home: the command reads it as a plain
# settings lookup, never a fallback copy (#3408). Override in
# secret_settings.py.
BUG_REPORT_DAILY_LIMIT = 30

######################################################################
# Settings given in secret_settings.py override those in this file.
######################################################################
# The default database is ALWAYS a test database under `evennia test`, whatever
# the test style (#3738). See server/conf/test_runner.py.
TEST_RUNNER = "server.conf.test_runner.GelatinousTestSuiteRunner"

try:
    from server.conf.secret_settings import *
except ImportError:
    print("secret_settings.py file not found or failed to import.")

# ---------------------------------------------------------------------
# Static files: hashed filenames so deploys are never invisible behind a
# CDN cache (see web/utils/staticfiles.py). Run `evennia collectstatic`
# after changing any static asset.
# ---------------------------------------------------------------------
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "web.utils.staticfiles.ForgivingManifestStaticFilesStorage",
    },
}

# ---------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------
# The colony runs 1:1 with real time (TIME_SYSTEM_SPEC). Evennia ships 2.0,
# which would have run the world at double speed the moment anything started
# using its gametime helpers. The canonical clock is world/gametime.py.
TIME_FACTOR = 1.0

# Ceiling on the ambient civilian population maintained by the director
# heartbeat (world/director/population.py). The loop trickles ONE civilian
# per beat toward this number and never exceeds it. 0 disables respawning.
CIVILIAN_POOL_MAX = 40
