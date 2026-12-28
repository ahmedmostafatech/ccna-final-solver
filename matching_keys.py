"""Reviewed SRWE diagrams and text variants used by the offline bank builder.

Raw matching_notes are preserved for provenance. Only these reviewed, prompt-bound
keys can drive the runner. None of the diagrams are loaded in a live exam.
"""
from __future__ import annotations

from urllib.parse import urlsplit

from solver import normalise


# Left labels are unique. Right labels may be shared, as in the switch categories.
# Use both the prompt and diagram filename so a renumbered article cannot attach
# a stale answer key to an unrelated question.
DIAGRAMS = {
    "CCNA-2-v7-final-exam-answers-10.png": (
        "Match the forwarding characteristic to its type.",
        {
            "appropriate for high performance computing applications": "cut-through",
            "forwarding process can begin after receiving the destination address": "cut-through",
            "may forward invalid frames": "cut-through",
            "error checking before forwarding": "store-and-forward",
            "forwarding process only begins after receiving the entire frame": "store-and-forward",
            "only forwards valid frames": "store-and-forward",
        },
    ),
    "CCNA-2-v7-final-exam-answers-13.png": (
        "Match the link state to the interface and protocol status.",
        {
            "Layer 1 problem": "down/down",
            "Layer 2 problem": "up/down",
            "disabled": "administratively down",
            "operational": "up/up",
        },
    ),
    "CCNA-2-v7-final-exam-answers-16.png": (
        "Match the description to the correct VLAN type.",
        {
            "native VLAN": "carries untagged traffic",
            "management VLAN": ("an IP address and subnet mask are assigned to this VLAN, allowing "
                                "the switch to be accessed by HTTP, Telnet, SSH, or SNMP"),
            "default VLAN": "all switch ports are assigned to this VLAN after initial bootup of the switch",
            "data VLANs": "configured to carry user generated traffic",
        },
    ),
    "2021-11-15_105846-ans.jpg": (
        "Match the step to each switch boot sequence description.",
        {
            "Step 1": "execute POST",
            "Step 2": "load the boot loader from ROM",
            "Step 3": "perform low-level CPU initialization",
            "Step 4": "flash file system initialization",
            "Step 5": "load the IOS",
            "Step 6": "transfer switch control to the IOS",
        },
    ),
    # The Q93 diagram mislabels discovery and request, and offers two positive
    # acknowledgements for ACK and NAK. Never assign a success message to NAK.
    # The four standard roles agree with Q97 and the earlier SRWE DHCP key.
    "1905334006.webp": (
        "Match the purpose with its DHCP message type.",
        {
            "DHCPDISCOVER": "A message that is used to locate any available DHCP server on a network",
            "DHCPOFFER": "A message that is used to suggest a lease to a client",
            "DHCPREQUEST": "A message that is used to identify the explicit server and lease offer to accept",
            "DHCPACK": "A message that is used to acknowledge that the lease is successful",
        },
    ),
    "2020-01-20_225135.jpg": (
        "Match each DHCP message type with its description.",
        {
            "DHCPDISCOVER": "a client initiating a message to find a DHCP server",
            "DHCPOFFER": "a DHCP server responding to the initial request by a client",
            "DHCPREQUEST": "the client accepting the IP address provided by the DHCP server",
            "DHCPACK": "the DHCP server confirming that the lease has been accepted",
        },
    ),
    "2021-11-16_223240.png": (
        "Match the DHCP message types to the order of the DHCPv4 process.",
        {"Step 1": "DHCPDISCOVER", "Step 2": "DHCPOFFER", "Step 3": "DHCPREQUEST", "Step 4": "DHCPACK"},
    ),
    "2020-04-28_074010.jpg": (
        "Match the step number to the sequence of stages that occur during the HSRP failover process.",
        {
            "Step 1": "The forwarding router fails.",
            "Step 2": "The standby router stops seeing hello messages from the forwarding router.",
            "Step 3": ("The standby router assumes the role of the forwarding router using both the IP "
                       "and MAC addresses of the virtual router."),
        },
    ),
}


def reviewed_keys(prompt: str, images: list[str]) -> tuple[dict, list[dict]]:
    for url in images:
        filename = urlsplit(url).path.rsplit("/", 1)[-1]
        if filename not in DIAGRAMS:
            continue
        title, mapping = DIAGRAMS[filename]
        if normalise(prompt) not in (normalise(title), normalise(title + " (Not all options are used.)")):
            continue
        variants = []
        if filename == "2021-11-15_105846-ans.jpg":
            variants.append({**mapping, "Step 3": "CPU register initializations"})
        elif filename == "1905334006.webp":
            variants.append({**mapping, "DHCPACK": "A message is used by a server to finalize a successful lease with a client"})
        elif filename == "2020-04-28_074010.jpg":
            # The alternate SRWE item splits the takeover into two steps.
            variants.append({
                **mapping,
                "Step 3": "The standby router assumes the role of the forwarding router.",
                "Step 4": "The new forwarding router assumes both the IP and MAC addresses of the virtual router.",
            })
        return dict(mapping), variants
    return {}, []
