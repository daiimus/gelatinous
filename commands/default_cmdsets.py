"""
Command sets

All commands in the game must be grouped in a cmdset.  A given command
can be part of any number of cmdsets and cmdsets can be added/removed
and merged onto entities at runtime.

To create new commands to populate the cmdset, see
`commands/command.py`.

This module wraps the default command sets of Evennia; overloads them
to add/remove commands from the default lineup. You can create your
own cmdsets by inheriting from them or directly from `evennia.CmdSet`.

"""


from evennia import default_cmds, CmdSet
from evennia.commands.default.general import CmdSetDesc
from commands import CmdCharacter
from commands.CmdLook import CmdLook
from commands import CmdInventory
from commands import CmdAdmin
from commands import CmdClothing
from commands import CmdMedical
from commands import CmdConsumption
from commands import CmdSmoke
from commands.CmdSpawnMob import CmdSpawnMob
from commands.CmdBuildTools import (CmdAirFill, CmdBuildingAudit,
                                    CmdRoomProfile)
from commands.CmdCoordSeed import CmdCoordSeed
from commands.CmdPatrol import CmdPatrol
from commands.CmdBug import CmdBug
from commands.CmdAdmin import CmdHeal, CmdPeace, CmdWeather, CmdResetMedical
from commands.CmdInsure import CmdInsure
from commands.CmdSoul import CmdSoul
from commands.CmdPin import CmdPin, CmdUnpin
from commands.CmdTrust import CmdDistrust, CmdTrust
from commands.CmdFollow import (
    CmdEscort, CmdFollow, CmdStopEscorting, CmdStopFollowing,
)
from commands.CmdStealth import CmdHide, CmdSearch, CmdSneak, CmdUnhide
from commands.CmdTheft import CmdPickpocket, CmdSteal
from commands.CmdRadio import CmdTransmit, CmdTune, CmdToggle
from commands.combat.cmdset_combat import CombatCmdSet
from commands.combat.special_actions import CmdAim, CmdGrapple
from commands.CmdThrow import CmdThrow, CmdPull, CmdCatch
from commands.CmdExplosives import (
    CmdRig, CmdDefuse, CmdScan, CmdDetonate, CmdDetonateList,
    CmdClearDetonator,
)
from commands.CmdBreach import CmdSabotage
from commands.CmdGraffiti import CmdGraffiti, CmdPress
from commands.CmdDoors import (CmdOpenDoor, CmdCloseDoor, CmdLockDoor,
                               CmdUnlockDoor, CmdKnock, CmdDoorAdmin)
from commands.CmdCharacter import CmdDescribe, CmdSkintone, CmdVoice
from commands.CmdCharacter import CmdRemember, CmdForget, CmdRecall, CmdMemory
from commands.CmdCommunication import (
    CmdSay, CmdTo, CmdWhisper, CmdEmote, CmdDotPose, CmdThink)
from commands.CmdFurniture import CmdSit, CmdLie, CmdStand
from commands.forensics import CmdAutopsy, CmdSever
from commands import CmdSurgical
from world.emote_templates import SOCIAL_COMMANDS
from commands.CmdArmor import CmdArmor, CmdArmorRepair, CmdSlot, CmdUnslot
from commands.shop import CmdBuy


class UnconsciousCmdSet(CmdSet):
    """
    Command set for unconscious characters.
    Only allows minimal OOC commands - no perception, movement, or actions.
    """
    key = "unconscious_cmdset"
    priority = 0  # Same as normal CharacterCmdSet since this replaces it entirely
    no_exits = True  # Prevent exit traversal when unconscious
    # Evennia gates object-supplied cmdsets on `no_objs`, INDEPENDENTLY
    # of `no_exits` -- the latter only filters ExitCmdSet out of the
    # object sets it has already decided to merge (cmdhandler.py:421).
    # Without this, every command a fixture in the room provides still
    # merged in, so an unconscious character at a bar counter could
    # order a drink aloud, empty the till, and work a locker (#2528).
    # The docstring says "no actions" three times; this is the flag that
    # means it.
    no_objs = True
    
    def at_cmdset_creation(self):
        """
        Add only commands that unconscious characters should be able to use.
        Unconscious = no perception, no movement, no actions.
        """
        # Essential OOC commands only. No stock @time here either: it
        # prints the real-world clock, and `help tokens` promises that
        # nothing does (#2819 removed it awake, #2691 while out cold).
        self.add(default_cmds.CmdHelp())      # Always allow help
        self.add(default_cmds.CmdWho())       # OOC player information
        
        # System commands
        self.add(default_cmds.CmdQuit())      # Can always quit
        
        # Staff commands (will be filtered by permissions anyway)
        self.add(default_cmds.CmdPy())        # Staff debugging
        self.add(default_cmds.CmdReload())    # Staff server management

        # Admin recovery commands stay available even while unconscious —
        # they're perm-locked (Builders/Developers), so regular players can't
        # use them, but staff can @heal themselves out of a state instead of
        # being locked out by the very state they're trying to fix.
        self.add(CmdHeal())
        self.add(CmdResetMedical())

        # NO look, NO movement, NO actions when unconscious


class DeathCmdSet(CmdSet):
    """
    Command set for dead characters.
    Only allows minimal OOC commands - no perception, no movement, no actions.
    """
    key = "death_cmdset"
    priority = 0  # Same as normal CharacterCmdSet since this replaces it entirely
    no_exits = True  # Prevent exit traversal when dead
    # See UnconsciousCmdSet above (#2528): `no_exits` does not imply
    # `no_objs`, and a corpse-to-be should not be working the till.
    no_objs = True
    
    def at_cmdset_creation(self):
        """
        Add only commands that dead characters should be able to use.
        Dead = no perception, no movement, no actions, minimal OOC only.
        """
        # Very minimal set - OOC information only
        self.add(default_cmds.CmdHelp())      # Always allow help
        self.add(default_cmds.CmdWho())       # OOC player information
        self.add(default_cmds.CmdQuit())      # Can always quit
        
        # Staff commands (will be filtered by permissions anyway)
        self.add(default_cmds.CmdPy())        # Staff debugging
        self.add(default_cmds.CmdReload())    # Staff server management

        # Admin recovery commands stay available even while dead — perm-locked,
        # so staff can @heal themselves back instead of being locked out.
        self.add(CmdHeal())
        self.add(CmdResetMedical())

        # NO look, NO time, NO movement, NO actions when dead


class CharacterCmdSet(default_cmds.CharacterCmdSet):
    """
    The `CharacterCmdSet` contains general in-game commands like `look`,
    `get`, etc available on in-game Character objects. It is merged with
    the `AccountCmdSet` when an Account puppets a Character.
    """

    key = "DefaultCharacter"

    def at_cmdset_creation(self):
        """
        Populates the cmdset
        """
        super().at_cmdset_creation()
        #
        # any commands you add below will overload the default ones.
        #
        # Add individual character commands
        self.add(CmdLook())          # aimed `look <target>` (#3596)
        self.add(CmdCharacter.CmdStats)
        self.add(CmdSpawnMob())
        self.add(CmdCoordSeed())
        self.add(CmdRoomProfile())
        self.add(CmdBuildingAudit())
        self.add(CmdAirFill())
        self.add(CmdPatrol())
        self.add(CmdAdmin.CmdHeal())
        self.add(CmdAdmin.CmdPeace())
        self.add(CmdAdmin.CmdKeywords())
        self.add(CmdWeather())
        
        # Standing sleeve policy for staff and play testing (#3667)
        self.add(CmdInsure())
        
        # Add bug reporting command
        self.add(CmdBug())

        # force override: an LLM-driven NPC perceives what it was made to do
        self.add(CmdAdmin.CmdForce())

        # Trust & consent (TRUST_AND_CONSENT_SPEC §4): the grant surface
        # behind the third-party action gate (world/consent.py).
        self.add(CmdTrust())
        self.add(CmdDistrust())

        # Movement coupling (trust spec Phase 3): follow trails, escort
        # ushers ahead; dragging stays emergent from grapple + movement.
        self.add(CmdFollow())
        self.add(CmdStopFollowing())
        self.add(CmdEscort())
        self.add(CmdStopEscorting())

        # Stealth (STEALTH_AND_DETECTION_SPEC P1-2 + passive tier): the
        # hide/search contest and the graded awareness store.
        self.add(CmdHide())
        self.add(CmdUnhide())
        self.add(CmdSneak())
        self.add(CmdSearch())

        # Theft (STEALTH_AND_DETECTION_SPEC §6.2): applied stealth — the
        # contest pointed at taking things.
        self.add(CmdSteal())
        self.add(CmdPickpocket())

        # Comm devices (RADIO_COMMS_SPEC Phase 1): transmit/tune/toggle,
        # device-general (radio is the first consumer). `to <radio>, msg`
        # also transmits (CmdTo retarget).
        self.add(CmdTransmit())
        self.add(CmdTune())
        self.add(CmdToggle())
        
        # Add aim command for ranged combat preparation
        self.add(CmdAim())
        
        # Add grapple command for initiating grappling combat
        self.add(CmdGrapple())

        # Posture / furniture — sit, lie, stand (FURNITURE_AND_POSTURE)
        self.add(CmdSit())
        self.add(CmdLie())
        self.add(CmdStand())
        
        # Add the entire combat command set
        self.add(CombatCmdSet)
        
        # Add inventory commands
        self.add(CmdInventory.CmdWield())
        self.add(CmdInventory.CmdUnwield())
        self.add(CmdInventory.CmdFreeHands())
        self.add(CmdInventory.CmdInventory())
        self.add(CmdInventory.CmdDrop())
        self.add(CmdInventory.CmdGet())
        self.add(CmdInventory.CmdPut())
        self.add(CmdInventory.CmdGive())
        
        # Add wrest command (non-combat item snatching)
        self.add(CmdInventory.CmdWrest())
        
        # Add frisk command (search characters/corpses)
        self.add(CmdInventory.CmdFrisk())
        
        # Add throw/grenade system commands
        self.add(CmdThrow())
        self.add(CmdPull())
        self.add(CmdCatch())
        self.add(CmdRig())
        self.add(CmdDefuse())
        
        # Add remote detonator commands
        self.add(CmdScan())
        self.add(CmdDetonate())
        self.add(CmdDetonateList())
        self.add(CmdClearDetonator())
        
        # Add character placement commands
        self.add(CmdCharacter.CmdLookPlace())
        self.add(CmdCharacter.CmdTempPlace())
        
        # Add graffiti system commands
        self.add(CmdGraffiti())
        self.add(CmdSabotage())
        self.add(CmdOpenDoor())
        self.add(CmdCloseDoor())
        self.add(CmdLockDoor())
        self.add(CmdUnlockDoor())
        self.add(CmdKnock())
        self.add(CmdDoorAdmin())
        self.add(CmdPress())
        
        # Add unified describe command (short desc + keyword + longdesc).
        # Replaces @longdesc, @shortdesc, and Evennia's default setdesc.
        self.add(CmdDescribe())
        self.add(CmdVoice())
        # Remove Evennia's default setdesc; the Short Description menu option
        # and `describe short <text>` now own the main description.
        self.remove(CmdSetDesc())

        # Remove Evennia's stock @time. `help tokens` states the premise
        # outright -- "there is no command that tells you the hour. A
        # character carrying nothing does not know what time it is." --
        # which is what makes a chrono worth carrying. CmdTime is locked
        # to perm(Player), so anyone could type it, and it prints
        # `datetime.now()`: the REAL-WORLD date, in the wrong century and
        # the wrong timezone. It did not merely defeat the timepiece
        # design, it broke the fiction (#2819). If an in-world clock
        # command is ever wanted, it reads colony_now().
        from evennia.commands.default.system import CmdTime
        self.remove(CmdTime())
        
        # Add skintone system command
        self.add(CmdSkintone())
        
        # Add identity system commands
        self.add(CmdRemember())
        self.add(CmdForget())
        self.add(CmdRecall())
        self.add(CmdMemory())
        self.add(CmdCharacter.CmdAppear())
        self.add(CmdCharacter.CmdStopAppearing())
        self.add(CmdCharacter.CmdPersonas())
        self.add(CmdCharacter.CmdPersona())

        # Add identity-aware communication commands (override Evennia defaults)
        self.add(CmdSay())
        self.add(CmdTo())
        self.add(CmdWhisper())
        self.add(CmdEmote())
        self.add(CmdDotPose())
        self.add(CmdThink())

        # Add pre-built social emote template commands (nod, shrug, etc.)
        for cmd_cls in SOCIAL_COMMANDS:
            self.add(cmd_cls())
        
        # Add clothing system commands
        self.add(CmdClothing.CmdWear())
        self.add(CmdClothing.CmdRemove())
        self.add(CmdClothing.CmdRollUp())
        self.add(CmdClothing.CmdZip())

        # Third-party clothing (#307, PR-H3).  Operates on
        # unconscious / dead / severed-appendage targets; conscious
        # cooperative path deferred to trust/consent layer.  See
        # ``help dress`` and ``help undress``.
        self.add(CmdClothing.CmdDress())
        self.add(CmdClothing.CmdUndress())

        # Smoke system (#454) — light / smoke / snuff.
        self.add(CmdSmoke.CmdLight())
        self.add(CmdSmoke.CmdSmoke())
        self.add(CmdSmoke.CmdSnuff())

        # Add armor system commands
        self.add(CmdArmor())
        self.add(CmdArmorRepair())
        self.add(CmdSlot())
        self.add(CmdUnslot())
        
        # Add medical system commands
        self.add(CmdMedical.CmdMedical())
        self.add(CmdMedical.CmdMedicalInfo())
        
        # Add medical administration commands
        self.add(CmdResetMedical())

        # Souls engine diagnostic (NPC_NEEDS_AND_GOALS_SPEC §8)
        self.add(CmdSoul())
        self.add(CmdPin())
        self.add(CmdUnpin())
        
        # Add consumption method commands
        self.add(CmdConsumption.CmdInject())
        self.add(CmdConsumption.CmdApply())
        self.add(CmdConsumption.CmdBandage())
        self.add(CmdConsumption.CmdEat())
        self.add(CmdConsumption.CmdDrink())
        self.add(CmdConsumption.CmdInhale())
        self.add(CmdConsumption.CmdChug())
        self.add(CmdConsumption.CmdDevour())
        # CmdConsumption.CmdSmoke() removed in #454 — superseded by
        # commands.CmdSmoke (added above).  The medical herb-smoking
        # surface can be reintegrated via the new command's brand /
        # item-tag system if/when herb items are built.
        
        # Add shop commands
        self.add(CmdBuy())

        # Add forensic command surfaces (PR-E)
        self.add(CmdAutopsy())
        self.add(CmdSever())

        # Surgical procedure commands (#307 follow-up).
        # Replaces the legacy ``surgery`` / ``operate`` aliases with
        # the procedural verb set: incise → harvest / install →
        # suture.  ``apply`` is now location-precision aware for
        # deep treatments.  See ``help procedures``.
        self.add(CmdSurgical.CmdIncise())
        self.add(CmdSurgical.CmdHarvest())
        self.add(CmdSurgical.CmdInstall())
        self.add(CmdSurgical.CmdSuture())

        # Surgical charting menu (#307, PR-OP1).  EvMenu-driven
        # planner over the procedure verbs — surgeon builds a
        # multi-step chart on the patient and commences it.  See
        # ``help operate``.
        from commands.CmdOperate import CmdOperate
        self.add(CmdOperate())

        # Cyberware dispatcher (#516): ``/<ability>`` toggles
        # installed augment abilities.  One command keyed on the
        # prefix constant — see ``world/medical/augments.py``.
        from commands.CmdCyberware import CmdCyberware
        self.add(CmdCyberware())

class AccountCmdSet(default_cmds.AccountCmdSet):
    """
    This is the cmdset available to the Account at all times. It is
    combined with the `CharacterCmdSet` when the Account puppets a
    Character. It holds game-account-specific commands, channel
    commands, etc.
    """

    key = "DefaultAccount"

    def at_cmdset_creation(self):
        """
        Populates the cmdset
        """
        super().at_cmdset_creation()
        #
        # any commands you add below will overload the default ones.
        #

        # Evennia's stock `charcreate` and `chardelete` come off (#3992).
        # Both are locked `cmd:pperm(Player)`, so any player could type
        # them, in a sleeve or out of one.
        #
        # `chardelete <name>` deletes a body for good after a yes/no. A
        # sleeve is made by `Account.create_character`, which gives it
        # the lock `delete:id(<account id>)`, so its own account passed,
        # for a living sleeve and for an archived one. The game never
        # deletes a sleeve: it archives it, and the body a respawn is
        # owed from, its record and its policy hang on that. A player
        # who deleted every sleeve they had was owed nothing, and the
        # next login gave them the first-character menu: a new name and
        # a new 300 points whenever they liked. (With an archived sleeve
        # left, a login points the respawn at that one.)
        #
        # `charcreate <name>` calls `Account.create_character` directly,
        # for any account under its limit of living sleeves, which is
        # any account whose sleeves are all archived. The body has none
        # of what the character menu or the website gives one.
        #
        # Nothing in the game uses either: the menu and the website make
        # sleeves, and the website shelves them. The out-of-character
        # screen stops naming them (`Account.ooc_appearance_template`,
        # and `Account.at_look` for an account with no character).
        from evennia.commands.default.account import CmdCharCreate, CmdCharDelete
        self.remove(CmdCharCreate())
        self.remove(CmdCharDelete())

        # Stock `ooc` and `ic` are staff's (#4000): the same commands
        # under a staff lock, put in place of Evennia's. A player has one
        # sleeve, a login wakes it and `quit` leaves it. `ooc` took a
        # sleeve off the grid at once for anyone who typed it.
        self.add(CmdAdmin.CmdIC())
        self.add(CmdAdmin.CmdOOC())


class UnloggedinCmdSet(default_cmds.UnloggedinCmdSet):
    """
    Command set available to the Session before being logged in.  This
    holds commands like creating a new account, logging in, etc.
    """

    key = "DefaultUnloggedin"

    def at_cmdset_creation(self):
        """
        Populates the cmdset
        """
        super().at_cmdset_creation()
        #
        # any commands you add below will overload the default ones.
        #


class SessionCmdSet(default_cmds.SessionCmdSet):
    """
    This cmdset is made available on Session level once logged in. It
    is empty by default.
    """

    key = "DefaultSession"

    def at_cmdset_creation(self):
        """
        This is the only method defined in a cmdset, called during
        its creation. It should populate the set with command instances.

        As and example we just add the empty base `Command` object.
        It prints some info.
        """
        super().at_cmdset_creation()
        #
        # any commands you add below will overload the default ones.
        #

