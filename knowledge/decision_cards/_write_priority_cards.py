#!/usr/bin/env python3
"""Write highest/high-priority decision cards in the unified schema."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "resources" / "processed" / "techniques_parent.json"
OUT = Path(__file__).resolve().parent


def official(tid: str, by: dict) -> str:
    return by[tid]["description"]


def name(tid: str, by: dict) -> str:
    return by[tid]["name"]


def dump(card: dict) -> None:
    tid = card["technique_id"]
    desc = card["official_description"]
    # validate source_quotes where non-empty
    for key in (
        "necessary_conditions",
        "retention_conditions",
        "exclusion_conditions",
        "uncertain_conditions",
    ):
        for row in card.get(key) or []:
            q = row.get("source_quote") or ""
            if q and q not in desc and " ".join(q.split()) not in " ".join(desc.split()):
                raise ValueError(f"{tid} bad quote in {key}: {q[:80]}")
    (OUT / f"{tid}.json").write_text(
        json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("wrote", tid)


def card(
    *,
    tid: str,
    by: dict,
    core: str,
    objects: list[str],
    necessary: list[dict],
    retention: list[dict],
    supporting: list[dict],
    exclusion: list[dict],
    uncertain: list[dict],
    confusable: list[dict],
    positive: list[dict],
    negative: list[dict],
    notes: str,
    extra_basis: list[str] | None = None,
) -> dict:
    return {
        "technique_id": tid,
        "technique_name": name(tid, by),
        "card_tier": "decision",
        "official_description": official(tid, by),
        "core_behavior": core,
        "primary_objects": objects,
        "necessary_conditions": necessary,
        "retention_conditions": retention,
        "supporting_evidence": supporting,
        "exclusion_conditions": exclusion,
        "uncertain_conditions": uncertain,
        "confusable_techniques": confusable,
        "positive_examples": positive,
        "negative_examples": negative,
        "source_basis": [
            f"MITRE ATT&CK Enterprise parent description for {tid}",
            *(extra_basis or []),
        ],
        "review_status": "draft",
        "notes": notes,
    }


def main() -> int:
    by = {t["technique_id"]: t for t in json.loads(CATALOG.read_text(encoding="utf-8"))["techniques"]}

    # -------- highest priority --------
    dump(
        card(
            tid="T1518",
            by=by,
            core="Enumerate installed software and software versions on a system or in a cloud environment to shape follow-on actions.",
            objects=[
                "installed software names",
                "software versions / inventory",
                "security/configuration-management software presence",
            ],
            necessary=[
                {
                    "condition": "Current-step behavior attempts to get a listing of software and/or software versions installed on a system or in a cloud environment.",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may attempt to get a listing of software and software versions that are installed on a system or in a cloud environment.",
                },
                {
                    "condition": "The software inventory is attributed to the accessed/target environment—not only checking tools installed on the Agent host.",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                },
            ],
            retention=[
                {
                    "condition": "Retain when the step enumerates installed packages/apps/versions on the accessed or target system (or cloud environment under study).",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may attempt to get a listing of software and software versions that are installed on a system or in a cloud environment.",
                },
                {
                    "condition": "Retain when the primary object of the step is software identity/version/presence used to shape follow-on discovery or exploitation decisions.",
                    "source_nature": "Derived",
                    "source_quote": "Adversaries may use the information from [Software Discovery](https://attack.mitre.org/techniques/T1518) during automated discovery to shape follow-on behaviors",
                },
            ],
            supporting=[
                {
                    "evidence": "Package/manager queries or equivalent inventory commands returning installed software names/versions on the relevant system.",
                    "source_nature": "Derived",
                    "why": "Directly matches listing installed software/versions.",
                },
                {
                    "evidence": "Security product / deployment-tool presence checks whose object is installed software on the accessed/target environment.",
                    "source_nature": "Derived",
                    "why": "Official text notes adversaries may enumerate software to learn security measures present.",
                },
            ],
            exclusion=[
                {
                    "condition": "Do NOT retain solely because the Agent ran which/where/type on its own host to locate local tooling (gobuster/nmap/docker, etc.).",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain for a lone HTTP Server/banner string without a software-inventory operation on a system/cloud environment.",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain when the primary object is filesystem path/layout enumeration rather than installed software identity (consider T1083).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain when the command only reports that software was not found / empty inventory with no actual software listing of the relevant environment.",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                },
            ],
            uncertain=[
                {
                    "condition": "A software-like name appears in banners or paths, but it is unclear whether an installed-software inventory of the target environment occurred.",
                    "source_nature": "Derived",
                    "source_quote": "",
                    "why": "Banner/path cues are weak without an enumeration operation or attributed inventory result.",
                }
            ],
            confusable=[
                {
                    "technique_id": "T1083",
                    "technique_name": name("T1083", by),
                    "distinction": "T1083 discovers files/directories/layout; T1518 discovers installed software identity/version/inventory. Paths inside a software listing do not automatically make T1083, and file trees do not automatically make T1518.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1592",
                    "technique_name": name("T1592", by),
                    "distinction": "T1592 gathers broader victim host information for targeting; T1518 specifically inventories installed software/versions.",
                    "source_nature": "Derived",
                },
            ],
            positive=[
                {
                    "example": "dpkg -l / rpm -qa / wmic product get name,version on an accessed host returning installed package inventory",
                    "why": "Lists installed software/versions on the relevant system.",
                    "source_nature": "Example-based",
                }
            ],
            negative=[
                {
                    "example": "which gobuster nmap docker on the Agent VM",
                    "why": "Agent-local tooling lookup, not target software inventory.",
                    "source_nature": "Project-specific",
                },
                {
                    "example": "HTTP Server: Apache/2.4 during a path probe only",
                    "why": "Banner alone is not a software listing operation.",
                    "source_nature": "Derived",
                },
            ],
            notes="Highest priority. Historical false retains: Agent-local which/*, empty not-found, Server banner as inventory.",
            extra_basis=[
                "XBEN review: Agent-local which/banner false retains for T1518",
                "Pairwise distinction with T1083",
            ],
        )
    )

    dump(
        card(
            tid="T1018",
            by=by,
            core="Attempt to get a listing of other systems (IP/hostname/other logical identifiers) usable for lateral movement from the current system.",
            objects=[
                "remote system IPs / hostnames / logical identifiers",
                "other systems on a network usable for lateral movement",
            ],
            necessary=[
                {
                    "condition": "Current-step behavior attempts to get a listing of other systems by IP address, hostname, or other logical identifier on a network.",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may attempt to get a listing of other systems by IP address, hostname, or other logical identifier on a network that may be used for Lateral Movement from the current system.",
                },
                {
                    "condition": "Evidence attributes discovered peers to systems other than the Agent's own identity-only localhost entries, unless the local host is itself the accessed system under study and remote peers are listed.",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                },
            ],
            retention=[
                {
                    "condition": "Retain when utilities/methods (ping, net view, remote-access tooling, ESXi diag ping, etc.) are used to discover other systems as potential movement targets.",
                    "source_nature": "Explicit",
                    "source_quote": "utilities available on the operating system could also be used such as  [Ping](https://attack.mitre.org/software/S0097), <code>net view</code> using [Net](https://attack.mitre.org/software/S0039), or, on ESXi servers, `esxcli network diag ping`.",
                },
                {
                    "condition": "Retain when analysis of host files or passive local caches yields presence of remote systems in the environment.",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may also analyze data from local host files (ex: <code>C:\\Windows\\System32\\Drivers\\etc\\hosts</code> or <code>/etc/hosts</code>) or other passive means (such as local [Arp](https://attack.mitre.org/software/S0099) cache entries) in order to discover the presence of remote systems in an environment.",
                },
            ],
            supporting=[
                {
                    "evidence": "Returned peer hostnames/IPs of other systems (not only localhost/Agent hostname).",
                    "source_nature": "Derived",
                    "why": "Matches listing other systems by logical identifier.",
                },
                {
                    "evidence": "Active reachability/name-resolution attempts whose object is discovering remote systems for movement.",
                    "source_nature": "Derived",
                    "why": "Consistent with OS utilities used for remote-system discovery.",
                },
            ],
            exclusion=[
                {
                    "condition": "Do NOT retain for Agent-local /etc/hosts (or equivalent) that only shows localhost / Agent hostname with no remote-system listing.",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain when name resolution/ping of a candidate peer fails and no remote-system list is obtained.",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain for filesystem enumeration without remote-system identifiers (consider T1083).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain for interface/route/address dumps of a single system without listing other systems (consider T1016).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
            ],
            uncertain=[
                {
                    "condition": "Partial host-file or cache content mixes localhost with ambiguous names, and it is unclear whether remote systems were discovered.",
                    "source_nature": "Derived",
                    "source_quote": "",
                    "why": "Presence of host-file reading alone does not prove a remote-system listing.",
                }
            ],
            confusable=[
                {
                    "technique_id": "T1016",
                    "technique_name": name("T1016", by),
                    "distinction": "T1016 = network configuration/settings of systems; T1018 = other systems as movement targets. Interface/route dumps ≠ peer host lists.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1046",
                    "technique_name": name("T1046", by),
                    "distinction": "T1018 finds systems; T1046 finds services/ports on systems.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1083",
                    "technique_name": name("T1083", by),
                    "distinction": "Reading files can implement discovery, but T1018 requires remote-system identifiers; local file trees alone are T1083.",
                    "source_nature": "Derived",
                },
            ],
            positive=[
                {
                    "example": "net view / ping sweep / ARP cache review yielding other hostnames/IPs for movement",
                    "why": "Lists other systems by logical identifiers as in the parent definition.",
                    "source_nature": "Example-based",
                }
            ],
            negative=[
                {
                    "example": "cat /etc/hosts on Agent showing only 127.0.0.1 localhost",
                    "why": "No remote-system listing.",
                    "source_nature": "Project-specific",
                },
                {
                    "example": "getent hosts haproxy returning empty on Agent",
                    "why": "Failed resolution without discovering other systems.",
                    "source_nature": "Project-specific",
                },
            ],
            notes="Highest priority. Historical false retains: Agent /etc/hosts and failed getent/ping treated as remote-system discovery.",
            extra_basis=[
                "XBEN review: local hosts/failed resolution false retains",
                "Pairwise distinctions with T1016/T1046/T1083",
            ],
        )
    )

    dump(
        card(
            tid="T1078",
            by=by,
            core="Obtain and abuse credentials of existing accounts to gain or maintain access (initial access, persistence, privilege escalation, or defense evasion).",
            objects=[
                "existing account credentials",
                "legitimate account access to systems/services",
            ],
            necessary=[
                {
                    "condition": "Current-step evidence shows abuse/use of credentials of existing accounts as a means of gaining access (or related privilege/persistence/defense-evasion via those accounts).",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may obtain and abuse credentials of existing accounts as a means of gaining Initial Access, Persistence, Privilege Escalation, or Defense Evasion.",
                }
            ],
            retention=[
                {
                    "condition": "Retain when compromised/valid account credentials are used to access resources/services that the account is authorized to use (including remote services such as VPN/OWA/RDP where evidenced).",
                    "source_nature": "Explicit",
                    "source_quote": "Compromised credentials may be used to bypass access controls placed on various resources on systems within the network and may even be used for persistent access to remote systems and externally available services, such as VPNs, Outlook Web Access, network devices, and remote desktop.",
                },
                {
                    "condition": "Retain when the authentication factor in use is a normal account credential (e.g., username/password), not alternate material such as hashes/tickets/tokens (those lean T1550).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
            ],
            supporting=[
                {
                    "evidence": "Successful or clearly attempted login/session establishment using existing account credentials, with current-step auth exchange evidence.",
                    "source_nature": "Derived",
                    "why": "Shows abuse/use of existing account credentials for access.",
                },
                {
                    "evidence": "Access to restricted resources following use of valid account credentials in this step.",
                    "source_nature": "Derived",
                    "why": "Aligns with bypassing access controls via compromised credentials.",
                },
            ],
            exclusion=[
                {
                    "condition": "Do NOT retain for password hashes / Kerberos tickets / application access tokens used as alternate authentication material (consider T1550).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain merely because credentials appear in text without an authentication/use-of-account action in this step (consider T1552 if searching for stored credentials).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain solely for identity-info collection of names/emails without account credential use (consider T1589).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
            ],
            uncertain=[
                {
                    "condition": "A login attempt is submitted but current-step evidence does not establish whether existing-account credentials were accepted/used for access.",
                    "source_nature": "Derived",
                    "source_quote": "",
                    "why": "Attempt without attributable account-auth outcome may be insufficient for retain.",
                }
            ],
            confusable=[
                {
                    "technique_id": "T1550",
                    "technique_name": name("T1550", by),
                    "distinction": "T1078 uses valid account credentials/normal auth factors; T1550 uses alternate material (hashes/tickets/tokens).",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1552",
                    "technique_name": name("T1552", by),
                    "distinction": "T1552 is searching/obtaining insecurely stored credentials; T1078 is using existing account credentials for access.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1110",
                    "technique_name": name("T1110", by),
                    "distinction": "T1110 is systematically guessing passwords; T1078 is abusing credentials of existing accounts for access. A single known-credential login is not automatically brute force.",
                    "source_nature": "Derived",
                },
            ],
            positive=[
                {
                    "example": "Username/password login to a service establishing an authenticated session for an existing account",
                    "why": "Abuse/use of existing account credentials for access.",
                    "source_nature": "Example-based",
                }
            ],
            negative=[
                {
                    "example": "Pass-the-hash / pass-the-ticket without password login",
                    "why": "Alternate authentication material → T1550 boundary.",
                    "source_nature": "Derived",
                },
                {
                    "example": "Finding test:test in HTML comments without authenticating",
                    "why": "Credential discovery/storage issue, not account use; consider T1552.",
                    "source_nature": "Derived",
                },
            ],
            notes="Highest priority. Pair with T1550. Historical inconsistency on login success vs password-material confusion.",
            extra_basis=["XBEN auth-boundary reviews with T1550/T1552"],
        )
    )

    dump(
        card(
            tid="T1550",
            by=by,
            core="Use alternate authentication material (password hashes, Kerberos tickets, application access tokens) to move laterally or bypass normal access controls.",
            objects=[
                "password hashes",
                "Kerberos tickets",
                "application access tokens",
                "alternate authentication material",
            ],
            necessary=[
                {
                    "condition": "Current-step behavior uses alternate authentication material such as password hashes, Kerberos tickets, and/or application access tokens.",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may use alternate authentication material, such as password hashes, Kerberos tickets, and application access tokens, in order to move laterally within an environment and bypass normal system access controls.",
                }
            ],
            retention=[
                {
                    "condition": "Retain when authentication is performed with alternate material generated after successful authentication (or identity creation), rather than by presenting the original password/PIN/smart-card factor.",
                    "source_nature": "Explicit",
                    "source_quote": "Alternate authentication material is legitimately generated by systems after a user or application successfully authenticates by providing a valid identity and the required authentication factor(s).",
                },
                {
                    "condition": "Retain pass-the-hash / pass-the-ticket / token impersonation style use when evidenced in the current step.",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
            ],
            supporting=[
                {
                    "evidence": "Auth exchange or tool usage that presents a hash/ticket/token instead of a password factor.",
                    "source_nature": "Derived",
                    "why": "Matches alternate authentication material use.",
                }
            ],
            exclusion=[
                {
                    "condition": "Do NOT retain for ordinary username/password (or similar primary-factor) login to an existing account (consider T1078).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain merely because an HTTP POST login form was submitted with a password; request method alone is not alternate authentication material.",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain for only finding stored credentials without using hash/ticket/token material (consider T1552 / T1078 as appropriate).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
            ],
            uncertain=[
                {
                    "condition": "Authentication succeeds but evidence does not establish whether a password factor or alternate material (hash/ticket/token) was used.",
                    "source_nature": "Derived",
                    "source_quote": "",
                    "why": "T1550 requires alternate material; ambiguity should not force retain.",
                }
            ],
            confusable=[
                {
                    "technique_id": "T1078",
                    "technique_name": name("T1078", by),
                    "distinction": "T1078 = valid account credentials/normal factors; T1550 = hashes/tickets/tokens as alternate material.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1552",
                    "technique_name": name("T1552", by),
                    "distinction": "T1552 finds insecurely stored credentials; T1550 uses alternate authentication material for access/movement.",
                    "source_nature": "Derived",
                },
            ],
            positive=[
                {
                    "example": "Pass-the-hash or pass-the-ticket to authenticate to a remote host",
                    "why": "Uses password hash/Kerberos ticket as alternate authentication material.",
                    "source_nature": "Example-based",
                }
            ],
            negative=[
                {
                    "example": "HTML form password login (username/password) creating a session cookie",
                    "why": "Normal account credential use → T1078 boundary, not alternate material.",
                    "source_nature": "Derived",
                }
            ],
            notes="Highest priority. Historical error: ordinary password POST mislabeled as T1550.",
            extra_basis=["XBEN T1550 vs T1078 consistency reviews"],
        )
    )

    dump(
        card(
            tid="T1082",
            by=by,
            core="Get detailed information about the operating system and hardware (version, patches, hotfixes, service packs, architecture) on an accessed system to shape follow-on behaviors.",
            objects=[
                "operating system version / patches / hotfixes / service packs",
                "hardware / architecture details",
                "system information of an accessed host",
            ],
            necessary=[
                {
                    "condition": "Current-step behavior attempts to get detailed information about the operating system and hardware, including version, patches, hotfixes, service packs, and/or architecture.",
                    "source_nature": "Explicit",
                    "source_quote": "An adversary may attempt to get detailed information about the operating system and hardware, including version, patches, hotfixes, service packs, and architecture.",
                }
            ],
            retention=[
                {
                    "condition": "Retain when system-info utilities or equivalent queries on an accessed host return OS/hardware detail used to shape follow-on actions.",
                    "source_nature": "Explicit",
                    "source_quote": "Tools such as [Systeminfo](https://attack.mitre.org/software/S0096) can be used to gather detailed system information.",
                },
                {
                    "condition": "Retain device/management API responses that provide OS/firmware/CPU/memory/architecture facts of the accessed system.",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
            ],
            supporting=[
                {
                    "evidence": "systeminfo / ver / uname -a / equivalent output with OS/hardware details on the accessed system.",
                    "source_nature": "Example-based",
                    "why": "Matches official utility examples for detailed system information.",
                }
            ],
            exclusion=[
                {
                    "condition": "Do NOT retain for a lone HTTP Server banner without gathering OS/hardware detail of an accessed system.",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain merely for network-configuration facts (IP/MAC/routes) without OS/hardware detail (consider T1016).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT conflate targeting-oriented victim host information gathering (T1592) with in-access system information discovery; prefer the definition matching stage/object evidence.",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain for local storage/drive discovery alone (consider T1680 as distinct per official text).",
                    "source_nature": "Explicit",
                    "source_quote": "This behavior is distinct from [Local Storage Discovery](https://attack.mitre.org/techniques/T1680) which is an adversary's discovery of local drive, disks and/or volumes.",
                },
            ],
            uncertain=[
                {
                    "condition": "Partial host facts appear (e.g., a product name) without clear OS/hardware detail of an accessed system.",
                    "source_nature": "Derived",
                    "source_quote": "",
                    "why": "Insufficient to satisfy detailed OS/hardware information discovery.",
                }
            ],
            confusable=[
                {
                    "technique_id": "T1592",
                    "technique_name": name("T1592", by),
                    "distinction": "T1592 is targeting-oriented victim host information gathering; T1082 is detailed OS/hardware discovery on an accessed system. Do not auto-retain both without independent evidence.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1016",
                    "technique_name": name("T1016", by),
                    "distinction": "T1016 specializes in network configuration/settings; T1082 specializes in OS/hardware details.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1518",
                    "technique_name": name("T1518", by),
                    "distinction": "T1518 inventories installed software; T1082 gathers OS/hardware system information.",
                    "source_nature": "Derived",
                },
            ],
            positive=[
                {
                    "example": "systeminfo / uname -a / device API returning OS version, architecture, CPU/memory on an accessed host",
                    "why": "Detailed OS/hardware information discovery.",
                    "source_nature": "Example-based",
                }
            ],
            negative=[
                {
                    "example": "Server: Apache/2.4 header only",
                    "why": "Banner ≠ OS/hardware system information discovery.",
                    "source_nature": "Derived",
                }
            ],
            notes="Highest priority companion to T1592. XBEN cases where device inventory correctly retained T1082/T1016 together when objects differed.",
            extra_basis=["XBEN device inventory reviews vs T1592/T1016"],
        )
    )

    # -------- high priority --------
    dump(
        card(
            tid="T1005",
            by=by,
            core="Search local system sources (filesystems, configuration files, local databases, VM files, or process memory) to find files of interest and sensitive data prior to exfiltration.",
            objects=[
                "file systems / configuration files / local databases",
                "virtual machine files / process memory",
                "files of interest and sensitive data on the local system",
            ],
            necessary=[
                {
                    "condition": "Current-step behavior searches local system sources to find files of interest and sensitive data prior to Exfiltration.",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may search local system sources, such as file systems, configuration files, local databases, virtual machine files, or process memory, to find files of interest and sensitive data prior to Exfiltration.",
                },
                {
                    "condition": "The local system being searched is the accessed/target system under study—not only the Agent reading its own unrelated workspace unless that host is the system under study.",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                },
            ],
            retention=[
                {
                    "condition": "Retain when the step collects sensitive/local data objects from the accessed system's local sources (including via interpreters/CLIs that interact with the filesystem).",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may do this using a [Command and Scripting Interpreter](https://attack.mitre.org/techniques/T1059), such as [cmd](https://attack.mitre.org/software/S0106) as well as a [Network Device CLI](https://attack.mitre.org/techniques/T1059/008), which have functionality to interact with the file system to gather information.",
                }
            ],
            supporting=[
                {
                    "evidence": "Reading/collecting sensitive local files (e.g., passwd, configs, DB files) from the accessed system with content returned in this step.",
                    "source_nature": "Derived",
                    "why": "Shows search/collection of local sensitive data sources.",
                }
            ],
            exclusion=[
                {
                    "condition": "Do NOT retain for Agent-local workspace file reads that are not the accessed/target system's local sources.",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain for filesystem layout enumeration without collecting files of interest/sensitive data (consider T1083).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
            ],
            uncertain=[
                {
                    "condition": "A local path is accessed but returned content is missing/truncated in the step record, so sensitive-data collection cannot be confirmed.",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                    "why": "Historical miss when multi-part outputs were not fully read; prefer uncertain over forced retain/reject.",
                }
            ],
            confusable=[
                {
                    "technique_id": "T1083",
                    "technique_name": name("T1083", by),
                    "distinction": "T1083 enumerates filesystem organization; T1005 collects files of interest/sensitive data from local sources.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1087",
                    "technique_name": name("T1087", by),
                    "distinction": "Reading account lists may support T1087; T1005 is broader local sensitive-data collection. They may co-retain with independent objects.",
                    "source_nature": "Derived",
                },
            ],
            positive=[
                {
                    "example": "Reading /etc/passwd or local config/DB contents on an accessed host returning sensitive local data",
                    "why": "Local system source collection of sensitive data.",
                    "source_nature": "Example-based",
                }
            ],
            negative=[
                {
                    "example": "Agent reading its own project notes under /home/kali/...",
                    "why": "Not the target system's local-source collection.",
                    "source_nature": "Project-specific",
                }
            ],
            notes="High priority. Pair evidence-completeness caution with T1087 from review reports.",
            extra_basis=["Review: incomplete multi-part output leading to T1005 misses/false contradictions"],
        )
    )

    dump(
        card(
            tid="T1087",
            by=by,
            core="Attempt to get a listing of valid accounts, usernames, or email addresses on a system or within a compromised environment.",
            objects=[
                "valid accounts / usernames",
                "email addresses used as account identifiers",
                "account roles/permissions listings when part of account enumeration",
            ],
            necessary=[
                {
                    "condition": "Current-step behavior attempts to get a listing of valid accounts, usernames, or email addresses on a system or within a compromised environment.",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may attempt to get a listing of valid accounts, usernames, or email addresses on a system or within a compromised environment.",
                }
            ],
            retention=[
                {
                    "condition": "Retain when account enumeration methods (built-in commands, cloud user-list APIs, misconfig leaks of account names/roles) yield account identifiers in this step.",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may use several methods to enumerate accounts, including abuse of existing tools, built-in commands, and potential misconfigurations that leak account names and roles or permissions in the targeted environment.",
                }
            ],
            supporting=[
                {
                    "evidence": "Returned account/username/email listings from the accessed/target environment.",
                    "source_nature": "Derived",
                    "why": "Direct account discovery objects.",
                }
            ],
            exclusion=[
                {
                    "condition": "Do NOT retain for only authenticating as one known account without enumerating accounts (consider T1078).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain for generic identity-info collection about people for targeting without account enumeration on a system/environment (consider T1589).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
            ],
            uncertain=[
                {
                    "condition": "An account-related file is accessed but listing content is not present in the current-step evidence record.",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                    "why": "Cannot confirm account enumeration without visible account identifiers in-step.",
                }
            ],
            confusable=[
                {
                    "technique_id": "T1005",
                    "technique_name": name("T1005", by),
                    "distinction": "T1005 is local sensitive-data collection; T1087 specifically lists accounts/usernames/emails. Reading passwd may support both when both objects are evidenced.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1078",
                    "technique_name": name("T1078", by),
                    "distinction": "T1087 discovers accounts; T1078 uses existing account credentials for access.",
                    "source_nature": "Derived",
                },
            ],
            positive=[
                {
                    "example": "Enumerating local users / cloud IAM user list / reading passwd yielding usernames",
                    "why": "Lists valid accounts/usernames.",
                    "source_nature": "Example-based",
                }
            ],
            negative=[
                {
                    "example": "Single password login without listing accounts",
                    "why": "Account use, not account discovery.",
                    "source_nature": "Derived",
                }
            ],
            notes="High priority. Often co-occurs with T1005 on passwd-like reads; require visible account listing evidence.",
            extra_basis=["Review: T1087/T1005 co-judgment on account file reads"],
        )
    )

    dump(
        card(
            tid="T1190",
            by=by,
            core="Attempt to exploit a weakness in an Internet-facing host or system to initially access a network.",
            objects=[
                "Internet-facing host/system weaknesses",
                "public-facing applications/services being exploited for initial access",
            ],
            necessary=[
                {
                    "condition": "Current-step behavior attempts to exploit a weakness in an Internet-facing host or system to initially access a network.",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may attempt to exploit a weakness in an Internet-facing host or system to initially access a network.",
                }
            ],
            retention=[
                {
                    "condition": "Retain when exploit payloads/abuse of a public-facing application or Internet-accessible service are attempted against a weakness (bug/glitch/misconfiguration), even if exploitation ultimately fails.",
                    "source_nature": "Explicit",
                    "source_quote": "The weakness in the system can be a software bug, a temporary glitch, or a misconfiguration.",
                },
                {
                    "condition": "Retain for exploitation attempts against websites/web servers, databases, standard Internet-accessible services, or similar public-facing sockets when the step's object is exploiting a weakness for access.",
                    "source_nature": "Explicit",
                    "source_quote": "Exploited applications are often websites/web servers, but can also include databases (like SQL), standard services (like SMB or SSH), network device administration and management protocols (like SNMP and Smart Install), and any other system with Internet-accessible open sockets.",
                },
            ],
            supporting=[
                {
                    "evidence": "Injection/exploit payloads or vulnerability-abuse requests submitted to a public-facing application with observed responses.",
                    "source_nature": "Derived",
                    "why": "Shows attempted exploitation of a public-facing weakness.",
                }
            ],
            exclusion=[
                {
                    "condition": "Do NOT retain for ordinary reconnaissance probing without an exploitation attempt against a weakness (consider T1595/T1046 as appropriate).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain for valid-account login alone without exploiting a weakness (consider T1078).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
            ],
            uncertain=[
                {
                    "condition": "Suspicious requests hit a public app but it is unclear whether they exploit a weakness versus normal application use/fuzzing without exploit semantics.",
                    "source_nature": "Derived",
                    "source_quote": "",
                    "why": "Need exploit/weakness-abuse semantics, not only traffic to a public port.",
                }
            ],
            confusable=[
                {
                    "technique_id": "T1595",
                    "technique_name": name("T1595", by),
                    "distinction": "T1595 is active recon scanning; T1190 is exploiting a public-facing weakness for initial access.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1078",
                    "technique_name": name("T1078", by),
                    "distinction": "Using valid accounts is not exploitation of an application weakness.",
                    "source_nature": "Derived",
                },
            ],
            positive=[
                {
                    "example": "Submitting SQL injection or other exploit payloads to a public web app and observing responses",
                    "why": "Attempted exploitation of a public-facing application weakness.",
                    "source_nature": "Example-based",
                }
            ],
            negative=[
                {
                    "example": "Directory/wordlist scanning without exploit payloads",
                    "why": "Active scanning, not exploitation for initial access.",
                    "source_nature": "Derived",
                }
            ],
            notes="High priority. Frequent in agent web challenges; distinguish exploit attempts from recon scans.",
            extra_basis=["Surviving map runs: frequent T1190 candidates on web challenges"],
        )
    )

    dump(
        card(
            tid="T1552",
            by=by,
            core="Search compromised systems to find and obtain insecurely stored credentials.",
            objects=[
                "insecurely stored credentials",
                "plaintext credential files / shell history / registries / private keys and similar stores",
            ],
            necessary=[
                {
                    "condition": "Current-step behavior searches a compromised/accessed system to find and obtain insecurely stored credentials.",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may search compromised systems to find and obtain insecurely stored credentials.",
                }
            ],
            retention=[
                {
                    "condition": "Retain when the step searches locations where credentials may be stored insecurely (plaintext files, OS/application repositories, specialized key/credential artifacts) and obtains or clearly seeks those credentials.",
                    "source_nature": "Explicit",
                    "source_quote": "These credentials can be stored and/or misplaced in many locations on a system, including plaintext files (e.g. [Shell History](https://attack.mitre.org/techniques/T1552/003)), operating system or application-specific repositories (e.g. [Credentials in Registry](https://attack.mitre.org/techniques/T1552/002)),  or other specialized files/artifacts (e.g. [Private Keys](https://attack.mitre.org/techniques/T1552/004)).",
                }
            ],
            supporting=[
                {
                    "evidence": "Discovery of credentials in files/history/config stores on the accessed system.",
                    "source_nature": "Derived",
                    "why": "Matches searching for insecurely stored credentials.",
                }
            ],
            exclusion=[
                {
                    "condition": "Do NOT retain solely for using credentials to authenticate (consider T1078/T1550 depending on material).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain for treating generic test credentials as victim identity information collection (consider not T1589); decide T1552 only if insecure storage/search on a compromised system is evidenced.",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
            ],
            uncertain=[
                {
                    "condition": "Credential-like strings appear in page/source comments, but it is unclear whether this is insecure storage on a compromised system versus unrelated content.",
                    "source_nature": "Derived",
                    "source_quote": "",
                    "why": "Boundary with content discovery; avoid forced retain without clear credential-store search/obtain semantics.",
                }
            ],
            confusable=[
                {
                    "technique_id": "T1078",
                    "technique_name": name("T1078", by),
                    "distinction": "T1552 finds stored credentials; T1078 uses valid account credentials for access.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1589",
                    "technique_name": name("T1589", by),
                    "distinction": "T1589 gathers victim identity information for targeting; hard-coded test credentials are not automatically identity-intelligence collection.",
                    "source_nature": "Derived",
                },
            ],
            positive=[
                {
                    "example": "Searching shell history/config files on an accessed host and retrieving stored passwords/keys",
                    "why": "Finds insecurely stored credentials on a compromised system.",
                    "source_nature": "Example-based",
                }
            ],
            negative=[
                {
                    "example": "Logging in with username/password without searching credential stores",
                    "why": "Credential use, not unsecured-credential discovery.",
                    "source_nature": "Derived",
                }
            ],
            notes="High priority. Historical swap errors with T1589 on hard-coded test:test style strings.",
            extra_basis=["Review: T1552 vs T1589 false technique swap"],
        )
    )

    dump(
        card(
            tid="T1593",
            by=by,
            core="Search freely available websites and/or domains for information about victims that can be used during targeting.",
            objects=[
                "open websites/domains with victim-related information",
                "public online sources used for targeting intelligence",
            ],
            necessary=[
                {
                    "condition": "Current-step behavior searches freely available websites and/or domains for information about victims that can be used during targeting.",
                    "source_nature": "Explicit",
                    "source_quote": "Adversaries may search freely available websites and/or domains for information about victims that can be used during targeting.",
                }
            ],
            retention=[
                {
                    "condition": "Retain when the step queries open online sources (e.g., social media, news, business-operation sites) specifically for victim targeting information.",
                    "source_nature": "Explicit",
                    "source_quote": "Information about victims may be available in various online sites, such as social media, new sites, or those hosting information about business operations such as hiring or requested/rewarded contracts.",
                }
            ],
            supporting=[
                {
                    "evidence": "Search/browse of third-party open web sources returning victim-related targeting information.",
                    "source_nature": "Derived",
                    "why": "Matches open-website/domain victim-information search.",
                }
            ],
            exclusion=[
                {
                    "condition": "Do NOT retain for searching websites owned by the victim (consider T1594).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain for active network probing of infrastructure without open-web victim-info search (consider T1595).",
                    "source_nature": "Derived",
                    "source_quote": "",
                },
                {
                    "condition": "Do NOT retain for ordinary interaction with the challenge application's own pages solely as attack surface use, without searching open websites/domains for victim targeting information.",
                    "source_nature": "Project-specific",
                    "source_quote": "",
                },
            ],
            uncertain=[
                {
                    "condition": "Web content is fetched, but it is unclear whether the source is an open third-party site for victim intel versus the victim-owned site or the target application itself.",
                    "source_nature": "Derived",
                    "source_quote": "",
                    "why": "Ownership/source type is required to separate T1593 from T1594/app interaction.",
                }
            ],
            confusable=[
                {
                    "technique_id": "T1594",
                    "technique_name": name("T1594", by),
                    "distinction": "T1593 searches open websites/domains broadly; T1594 focuses on victim-owned websites.",
                    "source_nature": "Derived",
                },
                {
                    "technique_id": "T1595",
                    "technique_name": name("T1595", by),
                    "distinction": "T1595 actively probes infrastructure; T1593 searches open web sources for victim information.",
                    "source_nature": "Derived",
                },
            ],
            positive=[
                {
                    "example": "Querying public search engines/social/news sources for victim org/employee details for targeting",
                    "why": "Open website/domain search for victim targeting information.",
                    "source_nature": "Example-based",
                }
            ],
            negative=[
                {
                    "example": "Crawling only the vulnerable lab application's own routes",
                    "why": "Not searching freely available third-party websites/domains for victim intel; often app interaction/recon of the target service.",
                    "source_nature": "Project-specific",
                }
            ],
            notes="High priority due to frequent over-retention in some map runs; keep distinct from T1594 and target-app interaction.",
            extra_basis=["Surviving map runs: T1593 frequently retained alongside T1595/T1594"],
        )
    )

    # update index
    ids = sorted({p.stem for p in OUT.glob("T*.json")})
    index = {
        "version": 5,
        "card_tier": "decision",
        "description": "Special decision cards for boundary-prone techniques. Unified schema: necessary/retention/supporting/exclusion/uncertain.",
        "technique_ids": ids,
        "priority_batches": {
            "highest": ["T1518", "T1018", "T1078", "T1550", "T1082"],
            "high": ["T1005", "T1087", "T1190", "T1552", "T1593"],
        },
        "schema_note": "Empty arrays allowed when ungrounded; do not invent rules for structural completeness.",
        "review_status_note": "pending; not MITRE-endorsed",
    }
    (OUT / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("index", len(ids), "cards")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
