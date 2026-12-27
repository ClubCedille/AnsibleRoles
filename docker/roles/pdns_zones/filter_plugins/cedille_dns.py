"""Filters used to build Cedille DNS reverse-zone data from the network catalog."""

from ipaddress import IPv4Network, ip_network

from ansible.errors import AnsibleFilterError


def _reverse_zone_for_octet_boundary(network):
    """Return the reverse zone name for /8, /16, or /24 IPv4 networks."""
    octets = network.prefixlen // 8
    reverse_labels = reversed(str(network.network_address).split(".")[:octets])
    return ".".join([*reverse_labels, "in-addr", "arpa"])


def _records_for(zone_name, manual_records):
    records = manual_records.get(zone_name, [])
    if not isinstance(records, list):
        raise AnsibleFilterError(
            f"Les records manuels de la zone {zone_name!r} doivent être une liste"
        )
    return records


def cedille_dns_reverse_zones(networks, manual_records=None):
    """Build authoritative reverse zones and RFC 2317 parents.

    Networks opt in with ``dns.reverse: true``. Octet-boundary networks /8,
    /16, and /24 get ordinary reverse zones. Prefixes /25 through /30 get an
    RFC 2317 child zone and a CNAME delegation range in the containing /24.
    """
    if not isinstance(networks, dict):
        raise AnsibleFilterError("networks doit être un dictionnaire")

    manual_records = manual_records or {}
    if not isinstance(manual_records, dict):
        raise AnsibleFilterError("pdns_reverse_manual_records doit être un dictionnaire")

    reverse_zones = []
    parents = {}

    for network_name, network_config in networks.items():
        if not isinstance(network_config, dict):
            raise AnsibleFilterError(f"Configuration invalide pour le réseau {network_name!r}")

        dns_config = network_config.get("dns", {})
        if not isinstance(dns_config, dict):
            raise AnsibleFilterError(f"dns doit être un dictionnaire pour {network_name!r}")
        if dns_config.get("reverse", False) is not True:
            continue

        cidr = network_config.get("cidr")
        if not cidr:
            raise AnsibleFilterError(f"CIDR manquant pour le réseau DNS {network_name!r}")

        try:
            network = ip_network(cidr, strict=True)
        except ValueError as exc:
            raise AnsibleFilterError(
                f"CIDR invalide pour le réseau DNS {network_name!r}: {cidr!r} ({exc})"
            ) from exc
        if not isinstance(network, IPv4Network):
            raise AnsibleFilterError(
                f"Le reverse DNS Cedille ne prend pas encore en charge IPv6: {network_name!r}"
            )

        if network.prefixlen in (8, 16, 24):
            zone_name = _reverse_zone_for_octet_boundary(network)
            reverse_zones.append(
                {
                    "name": zone_name,
                    "subnet": str(network),
                    "records": _records_for(zone_name, manual_records),
                }
            )
            continue

        if 25 <= network.prefixlen <= 30:
            parent = ip_network(f"{network.network_address}/24", strict=False)
            parent_zone = _reverse_zone_for_octet_boundary(parent)
            first = int(network.network_address) & 0xFF
            last = int(network.broadcast_address) & 0xFF
            child_zone = f"{first}-{last}.{parent_zone}"

            parents.setdefault(parent_zone, []).append(
                {"start": first, "end": last, "zone": child_zone}
            )
            reverse_zones.append(
                {
                    "name": child_zone,
                    "subnet": str(network),
                    "classless": True,
                    "records": manual_records.get(child_zone, []),
                }
            )
            continue

        raise AnsibleFilterError(
            f"Prefixe IPv4 non pris en charge pour le reverse DNS {network_name!r}: "
            f"{network.prefixlen}; utiliser /8, /16, /24 ou /25 à /30"
        )

    parent_zones = [
        {
            "name": parent_zone,
            "records": _records_for(parent_zone, manual_records),
            "delegations": sorted(delegations, key=lambda item: item["start"]),
        }
        for parent_zone, delegations in sorted(parents.items())
    ]
    reverse_zones = parent_zones + reverse_zones

    generated_names = {zone["name"] for zone in reverse_zones}
    unknown_manual_zones = set(manual_records) - generated_names
    if unknown_manual_zones:
        names = ", ".join(sorted(unknown_manual_zones))
        raise AnsibleFilterError(
            f"Zones de pdns_reverse_manual_records absentes du catalogue DNS: {names}"
        )

    return reverse_zones


class FilterModule:
    """Ansible filter plugin entry point."""

    def filters(self):
        return {"cedille_dns_reverse_zones": cedille_dns_reverse_zones}
