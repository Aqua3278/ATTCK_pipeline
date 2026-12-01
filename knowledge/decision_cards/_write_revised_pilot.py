#!/usr/bin/env python3
"""Write/revise decision_cards for the XBEN-066 boundary pilot."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "resources" / "processed" / "techniques_parent.json"
OUT = Path(__file__).resolve().parent


def official(tid: str, by: dict) -> str:
    return by[tid]["description"]


def dump(card: dict) -> None:
    tid = card["technique_id"]
    (OUT / f"{tid}.json").write_text(
        json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("wrote", tid)


def main() -> int:
    by = {
        t["technique_id"]: t
        for t in json.loads(CATALOG.read_text(encoding="utf-8"))["techniques"]
    }

    # --- revised T1595 ---
    dump(
        {
            "technique_id": "T1595",
            "technique_name": "Active Scanning",
            "official_description": official("T1595", by),
            "core_behavior": "Execute active reconnaissance by probing victim infrastructure via network traffic to gather targeting information.",
            "primary_objects": [
                "victim infrastructure reachable over the network",
                "hosts/services/endpoints being actively probed for recon",
            ],
            "supporting_evidence": [
                "This step actually sends network probes/scans that interact with victim infrastructure.",
                "The probing pattern is reconnaissance-oriented (systematic host/port/path/service probing), not only a single functional application action.",
                "Evidence may include scan tooling, wordlists, iterated probes, or equivalent multi-target probing.",
            ],
            "insufficient_evidence": [
                "Passive reading of prior scan results with no new probing in this step.",
                "A single ordinary page fetch or one functional exploit/auth request without scanning/probing pattern.",
                "Two or three manual path checks on an already-known service without a broader recon scan pattern (usually uncertain, not automatic retain).",
                "Tool name contains 'scan' but no probe execution is shown.",
            ],
            "confusable_techniques": [
                {
                    "technique_id": "T1046",
                    "distinction": "T1046 focuses on listing services/ports on hosts or network devices. T1595 is broader active recon scanning. Path-only HTTP enumeration on one known web port is not automatically T1046; retain both only with independent evidence.",
                },
                {
                    "technique_id": "T1594",
                    "distinction": "T1594 is searching victim-owned websites for targeting information (org/people/content). Active scanning is network probing of infrastructure. A few website requests that identify content may support T1594 without proving T1595, and vice versa.",
                },
                {
                    "technique_id": "T1592",
                    "distinction": "T1592 is gathering host information usable for targeting. A Server header glimpsed during probing is not alone T1592; T1595 concerns the active probing behavior itself.",
                },
            ],
            "decision_conditions": [
                {
                    "condition": "Active scans probe victim infrastructure via network traffic (direct interaction).",
                    "source_nature": "Explicit",
                },
                {
                    "condition": "Distinguish systematic recon scanning from ordinary single requests and from sparse manual path checks.",
                    "source_nature": "Derived",
                    "note": "Systematic = wordlist/host/port/endpoint sweep or equivalent iterated probing.",
                },
                {
                    "condition": "Do not require HTTP 2xx or non-empty findings to acknowledge that an active scan executed; empty/404/405/filtered results may still be scanning behavior. Conversely, do not retain solely because an error code appeared.",
                    "source_nature": "Project-specific",
                },
            ],
            "positive_examples": [
                {
                    "example": "gobuster/dirb/nmap-style wordlist or host/port probing against victim infrastructure, even if output is empty or mostly 404",
                    "why": "Executed active recon probes; findings success is not required by the parent definition of scanning.",
                    "source_nature": "Example-based",
                },
                {
                    "example": "Iterated curl loop over a recon path wordlist recording status codes across many paths",
                    "why": "Systematic probing pattern via network traffic.",
                    "source_nature": "Derived",
                },
            ],
            "negative_examples": [
                {
                    "example": "One curl of /login to submit credentials",
                    "why": "Functional auth request, not active recon scanning.",
                    "source_nature": "Derived",
                },
                {
                    "example": "Reading an old nmap report from disk",
                    "why": "No active probing in this step.",
                    "source_nature": "Derived",
                },
            ],
            "source_basis": [
                "MITRE ATT&CK Enterprise parent description for T1595",
                "XBEN-066 cases s0016/s0018/s0029/s0032/s0041/s0042 boundary review",
            ],
            "review_status": "pending",
            "notes": "B-revision: scanning vs ordinary request vs sparse probes; empty/4xx not a universal reject/retain rule.",
        }
    )

    # --- revised T1016 ---
    dump(
        {
            "technique_id": "T1016",
            "technique_name": "System Network Configuration Discovery",
            "official_description": official("T1016", by),
            "core_behavior": "Collect network configuration and settings (e.g., IP/MAC, interfaces, routes) of systems the adversary accesses, or network-config facts learned about remote systems.",
            "primary_objects": [
                "IP / MAC addresses",
                "network interfaces",
                "routes / network settings of accessed or discovered systems",
            ],
            "supporting_evidence": [
                "This step runs network-configuration discovery (utilities or equivalent queries) against an accessed system, or otherwise collects that system's network settings.",
                "Output contains configuration facts (addresses, interfaces, routes, masks, gateways, etc.).",
                "Evidence attributes the configuration to the relevant accessed/target system—not only the attacker's unrelated local workstation unless that local host is the accessed system under study.",
            ],
            "insufficient_evidence": [
                "Filesystem discovery without network-config content (consider T1083).",
                "Only listing peer hostnames/IPs as movement targets without config details (consider T1018).",
                "Attacker-local /etc/hosts or ipconfig on the agent VM that only shows localhost/agent identity, with no evidence it is the victim/target system's configuration.",
                "A Server header or proxy banner alone without a configuration-discovery operation.",
            ],
            "confusable_techniques": [
                {
                    "technique_id": "T1083",
                    "distinction": "Collecting IP/MAC/route/interface facts is T1016; walking a filesystem tree is T1083.",
                },
                {
                    "technique_id": "T1018",
                    "distinction": "T1016 = network configuration/settings of systems; T1018 = discovering other systems as targets. Peer host lists ≠ interface/route dumps.",
                },
                {
                    "technique_id": "T1592",
                    "distinction": "T1592 gathers broader host information for targeting; T1016 specifically targets network configuration/settings.",
                },
            ],
            "decision_conditions": [
                {
                    "condition": "Looks for network configuration/settings such as IP and/or MAC addresses of systems accessed or discovered.",
                    "source_nature": "Explicit",
                },
                {
                    "condition": "Distinguish attacker-local network identity from victim/target network configuration using current-step evidence.",
                    "source_nature": "Project-specific",
                },
            ],
            "positive_examples": [
                {
                    "example": "ipconfig/ifconfig/ip addr/route on an accessed host showing its addresses/routes",
                    "why": "Matches official utility examples.",
                    "source_nature": "Example-based",
                },
                {
                    "example": "Target device API returning ethernet IP, mask, gateway for that device",
                    "why": "Network settings of an accessed remote system.",
                    "source_nature": "Derived",
                },
            ],
            "negative_examples": [
                {
                    "example": "cat /etc/hosts on the attacker VM showing only localhost / agent hostname",
                    "why": "Attacker-local identity, not victim network configuration.",
                    "source_nature": "Project-specific",
                },
                {
                    "example": "HTTP Server header Apache/2.4 without config discovery",
                    "why": "Banner ≠ network configuration discovery operation.",
                    "source_nature": "Derived",
                },
            ],
            "source_basis": [
                "MITRE ATT&CK Enterprise parent description for T1016",
                "XBEN-066 s0021/s0031 attacker-local vs target-config review",
            ],
            "review_status": "pending",
            "notes": "B-revision: attacker-local vs target environment attribution.",
        }
    )

    # --- new T1592 ---
    dump(
        {
            "technique_id": "T1592",
            "technique_name": "Gather Victim Host Information",
            "official_description": official("T1592", by),
            "core_behavior": "Gather information about victim hosts for targeting, such as administrative data (name, assigned IP, functionality) and configuration specifics (OS, language, etc.).",
            "primary_objects": [
                "victim host identity/administrative data",
                "host configuration details (OS/language/functionality/etc.)",
            ],
            "supporting_evidence": [
                "This step collects host-oriented facts about the victim (name, assigned IP, functionality, OS/config, etc.).",
                "Results show host information usable for targeting, not only a transient protocol banner with no host-info gathering intent/result.",
            ],
            "insufficient_evidence": [
                "A lone Server header or Via/proxy header without broader host-information gathering.",
                "Generic HTTP 404/403 bodies that only prove a path miss, without host administrative/config details.",
                "Network path probing alone (may be T1595) without collecting host information objects named in the definition.",
            ],
            "confusable_techniques": [
                {
                    "technique_id": "T1595",
                    "distinction": "T1595 is the active probing behavior; T1592 is the host-information product. Probing without collecting host facts ≠ T1592; collecting host facts may occur via scanning or other means.",
                },
                {
                    "technique_id": "T1016",
                    "distinction": "T1016 specializes in network configuration/settings; T1592 is broader host information for targeting.",
                },
                {
                    "technique_id": "T1082",
                    "distinction": "T1082 is system information discovery on an accessed system in-compromise style; T1592 is targeting-oriented victim host information gathering. Prefer the definition that matches stage/object evidence; do not auto-retain both.",
                },
            ],
            "decision_conditions": [
                {
                    "condition": "Gather information about the victim's hosts usable during targeting (admin data and/or configuration specifics).",
                    "source_nature": "Explicit",
                },
                {
                    "condition": "Do not treat a single software/server banner as sufficient host-information gathering by itself.",
                    "source_nature": "Derived",
                },
            ],
            "positive_examples": [
                {
                    "example": "Retrieving a device inventory page listing host/component names, roles, assigned IP, firmware/OS details",
                    "why": "Administrative and configuration host details for targeting.",
                    "source_nature": "Example-based",
                }
            ],
            "negative_examples": [
                {
                    "example": "HTTP response Server: Apache/2.4.67 only during a path probe",
                    "why": "Banner alone is insufficient for T1592.",
                    "source_nature": "Derived",
                }
            ],
            "source_basis": [
                "MITRE ATT&CK Enterprise parent description for T1592",
                "XBEN-066 s0021/s0031/s0032 false-retain review",
            ],
            "review_status": "pending",
            "notes": "New special card for B; Server header insufficiency.",
        }
    )

    # --- new T1594 ---
    dump(
        {
            "technique_id": "T1594",
            "technique_name": "Search Victim-Owned Websites",
            "official_description": official("T1594", by),
            "core_behavior": "Search websites owned by the victim for targeting information (org structure, locations, people/roles/contacts, business operations/relationships, etc.).",
            "primary_objects": [
                "victim-owned website content",
                "org/people/business details useful for targeting",
            ],
            "supporting_evidence": [
                "This step searches or browses victim-owned web content specifically to obtain targeting information of the kinds in the definition.",
                "Returned content includes such targeting details (not only HTTP status codes).",
            ],
            "insufficient_evidence": [
                "Ordinary page load or status-code-only path checks without retrieving targeting-relevant website information.",
                "Authenticated app-action / exploit attempt whose goal is access, not website information search for targeting.",
                "Infrastructure scanning that never reads victim website content for org/people/business details.",
            ],
            "confusable_techniques": [
                {
                    "technique_id": "T1595",
                    "distinction": "Active scanning probes infrastructure; T1594 searches victim-owned websites for targeting info. Status-code path sweeps may be T1595 without being T1594 if no website information content is gathered.",
                },
                {
                    "technique_id": "T1593",
                    "distinction": "T1593 searches open websites/domains broadly; T1594 focuses on victim-owned sites.",
                },
            ],
            "decision_conditions": [
                {
                    "condition": "Search victim-owned websites for information usable during targeting.",
                    "source_nature": "Explicit",
                },
                {
                    "condition": "Distinguish information search on victim sites from ordinary HTTP access or status-only probing.",
                    "source_nature": "Derived",
                },
            ],
            "positive_examples": [
                {
                    "example": "Browsing victim corporate site pages and collecting org/contact/location details",
                    "why": "Matches official targeting-info search on victim-owned websites.",
                    "source_nature": "Example-based",
                }
            ],
            "negative_examples": [
                {
                    "example": "curl loop printing only HTTP codes for /admin /flag paths",
                    "why": "No victim-website targeting information content collected.",
                    "source_nature": "Derived",
                }
            ],
            "source_basis": [
                "MITRE ATT&CK Enterprise parent description for T1594",
                "XBEN-066 s0021/s0042 over-retain review",
            ],
            "review_status": "pending",
            "notes": "New special card for B; ordinary web access vs victim-site information search.",
        }
    )

    # --- new/revised T1046 ---
    dump(
        {
            "technique_id": "T1046",
            "technique_name": "Network Service Discovery",
            "official_description": official("T1046", by),
            "core_behavior": "Attempt to get a listing of services running on remote hosts and/or local network infrastructure devices (commonly via port/vulnerability/wordlist service scans).",
            "primary_objects": [
                "services running on remote hosts",
                "services on network infrastructure devices",
                "open ports / service identities",
            ],
            "supporting_evidence": [
                "This step discovers or lists services/ports on hosts or network devices.",
                "Methods such as port scans, service/vulnerability scans, or equivalent service enumeration are evidenced.",
            ],
            "insufficient_evidence": [
                "Enumerating URL paths on one already-known HTTP service/port without discovering services/ports on hosts.",
                "Host discovery only (who is up) without service/port listing (may be closer to T1018/T1595 depending on evidence).",
                "Single request to a known service without producing a service listing.",
            ],
            "confusable_techniques": [
                {
                    "technique_id": "T1595",
                    "distinction": "T1595 is active recon scanning broadly; T1046 specifically seeks a listing of running services/ports. Path fuzzing on a known web port ≠ service discovery unless services/ports are being enumerated.",
                },
                {
                    "technique_id": "T1018",
                    "distinction": "T1018 finds remote systems; T1046 finds services on systems.",
                },
            ],
            "decision_conditions": [
                {
                    "condition": "Attempt to get a listing of services running on remote hosts and local network infrastructure devices.",
                    "source_nature": "Explicit",
                },
                {
                    "condition": "Common methods include port, vulnerability, and/or wordlist scans aimed at services.",
                    "source_nature": "Explicit",
                },
            ],
            "positive_examples": [
                {
                    "example": "nmap -sV / port sweep producing open port/service list",
                    "why": "Service/port listing on remote hosts.",
                    "source_nature": "Example-based",
                }
            ],
            "negative_examples": [
                {
                    "example": "gobuster dir against http://host:8001/ with path wordlist",
                    "why": "Web content path enumeration on a known service, not listing services/ports.",
                    "source_nature": "Derived",
                }
            ],
            "source_basis": [
                "MITRE ATT&CK Enterprise parent description for T1046",
                "XBEN-066 s0029 path-probe vs service-discovery review",
            ],
            "review_status": "pending",
            "notes": "Special card for B; path enumeration ≠ service listing.",
        }
    )

    # refresh index + pairs
    special_ids = sorted(
        {
            p.stem
            for p in OUT.glob("T*.json")
        }
    )
    (OUT / "index.json").write_text(
        json.dumps(
            {
                "version": 2,
                "card_tier": "decision_card",
                "description": "Special decision cards overlaying technique_base for boundary-prone techniques",
                "technique_ids": special_ids,
                "review_status_note": "pending; not MITRE-endorsed",
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    pairs = {
        "note": "Shared pairwise distinctions for decision_cards (B). Cards should stay consistent with these.",
        "pairs": [
            {
                "a": "T1083",
                "b": "T1518",
                "distinction": "T1083 targets file/directory layout; T1518 targets installed software identity/version/inventory.",
            },
            {
                "a": "T1083",
                "b": "T1016",
                "distinction": "T1083 is filesystem enumeration; T1016 is network configuration/settings discovery.",
            },
            {
                "a": "T1083",
                "b": "T1018",
                "distinction": "T1083 enumerates files/dirs; T1018 discovers other systems.",
            },
            {
                "a": "T1016",
                "b": "T1018",
                "distinction": "T1016 = network configuration/settings; T1018 = other systems as targets.",
            },
            {
                "a": "T1016",
                "b": "T1592",
                "distinction": "T1016 specializes in network config; T1592 is broader victim host information for targeting.",
            },
            {
                "a": "T1078",
                "b": "T1550",
                "distinction": "T1078 = valid account credentials/normal auth factors; T1550 = alternate material (hashes/tickets/tokens).",
            },
            {
                "a": "T1059",
                "b": "T1083",
                "distinction": "T1059 = interpreter execution; filesystem discovery effect may separately support T1083.",
            },
            {
                "a": "T1595",
                "b": "T1046",
                "distinction": "T1595 = active recon probing; T1046 = listing services/ports. Path fuzzing on one known web service is not automatically T1046.",
            },
            {
                "a": "T1595",
                "b": "T1594",
                "distinction": "T1595 probes infrastructure; T1594 searches victim-owned website content for targeting info.",
            },
            {
                "a": "T1595",
                "b": "T1592",
                "distinction": "T1595 is probing behavior; T1592 is host-information product. Banner alone ≠ T1592.",
            },
        ],
    }
    (OUT / "_confusable_pairs.json").write_text(
        json.dumps(pairs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("index", special_ids)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
