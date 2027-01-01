"""
Server startstop hooks

This module contains functions called by Evennia at various
points during its startup, reload and shutdown sequence. It
allows for customizing the server operation as desired.

This module must contain at least these global functions:

at_server_init()
at_server_start()
at_server_stop()
at_server_reload_start()
at_server_reload_stop()
at_server_cold_start()
at_server_cold_stop()

"""


def at_server_init():
    """
    This is called first as the server is starting up, regardless of how.
    """
    pass


def at_server_start():
    """
    This is called every time the server starts up, regardless of
    how it was shut down.
    """
    # #505: re-arm or cook off grenade fuses that crossed the reload
    try:
        from commands.explosion_utils import sweep_armed_grenades
        rearmed, detonated = sweep_armed_grenades()
        if rearmed or detonated:
            from evennia.utils import logger
            logger.log_info(f"Grenade fuse sweep: {rearmed} re-armed, "
                            f"{detonated} overdue (detonating).")
    except Exception:  # noqa: BLE001 — a broken sweep must not stop the boot
        from evennia.utils import logger
        logger.log_trace("Grenade fuse sweep failed.")

    # #2450: a reload inside the ~6s death curtain dropped the
    # non-persistent delay() chain that is the ONLY caller of
    # start_death_progression, wedging the dier permanently —
    # db.death_processed is persistent, so at_death never retries.
    try:
        from typeclasses.death_progression import sweep_wedged_deaths
        restarted = sweep_wedged_deaths()
        if restarted:
            from evennia.utils import logger
            logger.log_info(f"Death progression sweep: {restarted} "
                            f"wedged death(s) restarted.")
    except Exception:  # noqa: BLE001 — a broken sweep must not stop the boot
        from evennia.utils import logger
        logger.log_trace("Death progression sweep failed.")

    # #2774: a channel's tell lives in the PERSISTENT tier while the
    # record that manages it lives in ndb, so a reload mid-channel left
    # the actor described by the act forever, with no path back.
    try:
        from world.channeled import sweep_stranded_tells
        cleared = sweep_stranded_tells()
        if cleared:
            from evennia.utils import logger
            logger.log_info(f"Channel tell sweep: {cleared} stranded "
                            f"tell(s) cleared.")
    except Exception:  # noqa: BLE001 — a broken sweep must not stop the boot
        from evennia.utils import logger
        logger.log_trace("Channel tell sweep failed.")

    # #2482: the aim tell is the third thing the comment below names and
    # the one it never rebuilt. `override_place` persists, `ndb.aiming_at`
    # does not, and every clear site is gated on the ndb — so `aim stop`
    # refused to clear a tell that was still showing.
    try:
        from world.combat.utils import sweep_stranded_aim_tells
        cleared = sweep_stranded_aim_tells()
        if cleared:
            from evennia.utils import logger
            logger.log_info(f"Aim tell sweep: {cleared} stranded tell(s) "
                            f"cleared.")
    except Exception:  # noqa: BLE001 — a broken sweep must not stop the boot
        from evennia.utils import logger
        logger.log_trace("Aim tell sweep failed.")

    # Combat re-link sweep: handler entries survive a reload in db, but
    # ALL ndb state dies with the process — handler refs, melee
    # proximity, aim (aim is swept just above). Without this, any
    # melee fight that crosses a
    # reload wedges forever: both sides immortal behind an empty
    # proximity set while the ticker burns rounds, and the command
    # layer thinks nobody is fighting.
    try:
        from evennia.scripts.models import ScriptDB

        from world.combat.constants import (COMBAT_SCRIPT_KEY, DB_CHAR,
                                            NDB_COMBAT_HANDLER)
        from world.combat.proximity import establish_proximity
        relinked = fights = 0
        for handler in ScriptDB.objects.filter(db_key=COMBAT_SCRIPT_KEY,
                                               db_is_active=True):
            chars = [e.get(DB_CHAR) for e in (handler.db.combatants or [])]
            chars = [c for c in chars if c and c.pk]
            if not chars:
                continue
            fights += 1
            for char in chars:
                setattr(char.ndb, NDB_COMBAT_HANDLER, handler)
                relinked += 1
            # rebuild melee proximity for mutually-engaged pairs (grapples
            # set mutual targets, so they re-establish here too)
            #
            # SAME ROOM ONLY. A handler explicitly manages MULTI-ROOM
            # combat — it carries `db.managed_rooms`, a list — so two
            # combatants on one handler are not necessarily in one room.
            # Mutual engagement was the only test, so a fight that
            # spanned rooms (someone who fled next door, a ranged
            # exchange across a boundary) came back from a reload with
            # MELEE proximity between characters who cannot reach each
            # other — adjacency the geometry does not support (#2748).
            #
            # The comment above is right about why the sweep exists: a
            # melee fight crossing a reload loses its proximity set
            # while the ticker keeps burning rounds. It just restored
            # more than it should.
            for i, one in enumerate(chars):
                for two in chars[i + 1:]:
                    try:
                        if one.location is not two.location:
                            continue
                        if handler._are_characters_in_mutual_combat(one, two):
                            establish_proximity(one, two)
                    except Exception:  # noqa: BLE001 — a bad pair skips
                        continue
        if relinked:
            from evennia.utils import logger
            logger.log_info(f"Combat re-link sweep: {relinked} combatants "
                            f"re-linked across {fights} live fights.")
    except Exception:  # noqa: BLE001 — a broken sweep must not stop the boot
        from evennia.utils import logger
        logger.log_trace("Combat re-link sweep failed.")

    # #3579: a fall is a delay() chain that dies on reload; the persisted
    # `db.falling` record survives. Resume every recorded fall at its
    # true remaining time, and start one for anything found hanging in
    # an air cell with no record that cannot stay up.
    try:
        from world.gravity import sweep_airborne
        resumed, started = sweep_airborne()
        if resumed or started:
            from evennia.utils import logger
            logger.log_info(f"Airborne sweep: {resumed} falls resumed, "
                            f"{started} started.")
    except Exception:  # noqa: BLE001 — a broken sweep must not stop the boot
        from evennia.utils import logger
        logger.log_trace("Airborne sweep failed.")

    # #4012: the character menu lives in memory, so a restart of the
    # Server takes it from whoever was at it, and they are left connected
    # with nothing on the screen. Here and not in `at_server_reload_start`:
    # a reset, and a Server that died and was started again under a Portal
    # that stayed up, keep the connections too, and with nobody connected
    # there is nothing to do. Evennia calls the start hooks BEFORE it
    # attaches the connections that were open again (`run_init_hooks`,
    # then `portal_sessions_sync`, in the one step that handles the
    # Portal's reply to the Server's request for its sessions), so there
    # is nobody to place yet. It is done as soon as that step is over.
    from twisted.internet import reactor
    reactor.callLater(0, place_connections)


def place_connections():
    """Put the connections a restart left out of character where a login
    would put them (#4012). Scheduled by `at_server_start`."""
    from evennia.utils import logger
    try:
        from commands.charcreate import place_connections_after_a_restart
        opened, woken = place_connections_after_a_restart()
        if opened or woken:
            logger.log_info(f"Connections placed after the restart: "
                            f"{opened} character menu(s) opened, "
                            f"{woken} connection(s) woken.")
    except Exception:  # noqa: BLE001 — a broken sweep must not stop the boot
        logger.log_trace("Placing connections after the restart failed.")


def at_server_stop():
    """
    This is called just before the server is shut down, regardless
    of it is for a reload, reset or shutdown.
    """
    # #2672: the signal ring checkpoints every 25 emits, so everything
    # since the last multiple of 25 dies with the process. `flush()`
    # existed for exactly this and its docstring named two callers it
    # never had -- measured live, the newest checkpointed row was 58
    # minutes old, about 35 signals of colony history one reload from
    # gone.
    try:
        from world.wsis import flush
        flush()
    except Exception:  # noqa: BLE001 — a checkpoint never blocks a stop
        from evennia.utils import logger
        logger.log_trace("WSIS checkpoint on shutdown failed.")

    pass


def at_server_reload_start():
    """
    This is called only when server starts back up after a reload.
    """
    pass


def at_server_reload_stop():
    """
    This is called only time the server stops before a reload.
    """
    pass


def at_server_cold_start():
    """
    This is called only when the server starts "cold", i.e. after a
    shutdown or a reset.
    """
    pass


def at_server_cold_stop():
    """
    This is called only when the server goes down due to a shutdown or
    reset.
    """
    pass
