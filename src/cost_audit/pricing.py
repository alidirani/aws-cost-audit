"""Approximate on-demand list prices used to size findings (USD, us-east-1).

These turn a finding into a monthly number so findings can be ranked. They are
estimates, not a bill: other regions are usually within 10-20%, and prices
change. Check the AWS pricing calculator before quoting a number to anyone.
"""

HOURS_PER_MONTH = 730
GIB = 1024**3

# EBS storage, per GiB-month.
EBS_GB_MONTH = {
    "gp2": 0.10,
    "gp3": 0.08,
    "io1": 0.125,
    "io2": 0.125,
    "st1": 0.045,
    "sc1": 0.015,
    "standard": 0.05,
}
SNAPSHOT_GB_MONTH = 0.05

# Every public IPv4 address, attached or not, since February 2024.
PUBLIC_IPV4_HOUR = 0.005

NAT_GATEWAY_HOUR = 0.045
LOAD_BALANCER_HOUR = {"application": 0.0225, "network": 0.0225}
LOGS_GB_MONTH = 0.03
ECR_GB_MONTH = 0.10

# Fargate, per vCPU-hour and per GB-hour.
FARGATE_X86 = {"vcpu": 0.04048, "gb": 0.004445}
FARGATE_ARM = {"vcpu": 0.03238, "gb": 0.00356}
FARGATE_SPOT_DISCOUNT = 0.70

# EC2 Linux on-demand, per hour, for the "large" size of each family.
# Other sizes scale linearly (xlarge = 2x large, and so on).
EC2_LARGE_HOUR = {
    "m5": 0.096,
    "m6i": 0.096,
    "m7i": 0.1008,
    "m7g": 0.0816,
    "c5": 0.085,
    "c6i": 0.085,
    "c7i": 0.08925,
    "c7g": 0.0725,
    "r5": 0.126,
    "r6i": 0.126,
    "r7i": 0.1323,
    "r7g": 0.1071,
    "t3": 0.0832,
    "t3a": 0.0752,
    "t4g": 0.0672,
}

SIZE_FACTOR = {
    "nano": 1 / 16,
    "micro": 1 / 8,
    "small": 1 / 4,
    "medium": 1 / 2,
    "large": 1,
    "xlarge": 2,
    "2xlarge": 4,
    "4xlarge": 8,
    "8xlarge": 16,
    "12xlarge": 24,
    "16xlarge": 32,
}

# x86 family -> the Graviton family to move to.
GRAVITON_FAMILY = {
    "m5": "m7g",
    "m6i": "m7g",
    "m7i": "m7g",
    "c5": "c7g",
    "c6i": "c7g",
    "c7i": "c7g",
    "r5": "r7g",
    "r6i": "r7g",
    "r7i": "r7g",
    "t3": "t4g",
    "t3a": "t4g",
}


def monthly(hourly: float) -> float:
    return hourly * HOURS_PER_MONTH


def ec2_hourly(instance_type: str) -> float | None:
    """On-demand price of an instance type, or None when it is not in the table."""
    family, _, size = instance_type.partition(".")
    base = EC2_LARGE_HOUR.get(family)
    factor = SIZE_FACTOR.get(size)
    if base is None or factor is None:
        return None
    return base * factor


def graviton_equivalent(instance_type: str) -> str | None:
    family, _, size = instance_type.partition(".")
    target = GRAVITON_FAMILY.get(family)
    return f"{target}.{size}" if target else None


def fargate_monthly(cpu_units: int, memory_mib: int, arm: bool) -> float:
    """Monthly on-demand cost of one Fargate task."""
    rates = FARGATE_ARM if arm else FARGATE_X86
    hourly = cpu_units / 1024 * rates["vcpu"] + memory_mib / 1024 * rates["gb"]
    return monthly(hourly)
