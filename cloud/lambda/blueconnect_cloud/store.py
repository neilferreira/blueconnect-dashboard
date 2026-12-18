"""DynamoDB storage, one table.

    pk                  sk             what
    READING#<device>    <measured_at>  one reading
    DEVICE              <device>       when the device last reported, how many readings
    STATE#<device>      <name>         alert state: ph, orp_mv or heartbeat

Times are UTC strings, YYYY-MM-DDTHH:MM:SSZ, so they sort in time order.
One reading every half hour is about 17,500 small items a year.
"""

from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

READING_FIELDS = (
    "device_id", "measured_at", "received_at", "temperature_c", "ph", "orp_mv",
    "battery_mv", "battery_percent", "conductivity_us_cm", "salinity_g_l",
    "raw_frame", "response_seconds", "device_name", "simulated",
)
INTEGER_FIELDS = ("battery_mv", "battery_percent", "readings")


def _encode(values: dict) -> dict:
    item = {}
    for key, value in values.items():
        if value is None:
            continue
        item[key] = Decimal(str(value)) if isinstance(value, float) else value
    return item


def _decode(item: dict) -> dict:
    values = {}
    for key, value in item.items():
        if isinstance(value, Decimal):
            value = int(value) if key in INTEGER_FIELDS else float(value)
        values[key] = value
    return values


def _condition_failed(error: ClientError) -> bool:
    return error.response["Error"]["Code"] == "ConditionalCheckFailedException"


class Store:
    def __init__(self, table_name: str, resource=None):
        self.table = (resource or boto3.resource("dynamodb")).Table(table_name)

    def add_reading(self, reading: dict) -> bool:
        """Store a reading. Returns False when it was already there."""
        item = _encode({field: reading.get(field) for field in READING_FIELDS})
        item["simulated"] = bool(reading.get("simulated"))
        item["pk"] = "READING#" + reading["device_id"]
        item["sk"] = reading["measured_at"]
        try:
            self.table.put_item(Item=item, ConditionExpression="attribute_not_exists(pk)")
        except ClientError as error:
            if _condition_failed(error):
                return False
            raise
        self._count_reading(reading)
        return True

    def _count_reading(self, reading: dict) -> None:
        key = {"pk": "DEVICE", "sk": reading["device_id"]}
        names = {"#count": "readings", "#last": "last_measured_at", "#simulated": "simulated"}
        values = {":one": 1, ":at": reading["measured_at"], ":simulated": bool(reading.get("simulated"))}
        assignments = ["#last = :at", "#simulated = :simulated"]
        if reading.get("device_name"):
            names["#name"] = "device_name"
            values[":name"] = reading["device_name"]
            assignments.append("#name = :name")
        try:
            self.table.update_item(
                Key=key,
                UpdateExpression="ADD #count :one SET " + ", ".join(assignments),
                ConditionExpression="attribute_not_exists(#last) OR #last < :at",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )
        except ClientError as error:
            if not _condition_failed(error):
                raise
            # An older reading delivered late: count it, keep the newer "last reported" time.
            self.table.update_item(
                Key=key,
                UpdateExpression="ADD #count :one",
                ExpressionAttributeNames={"#count": "readings"},
                ExpressionAttributeValues={":one": 1},
            )

    def _query(self, **arguments) -> list[dict]:
        items = []
        while True:
            page = self.table.query(**arguments)
            items.extend(page["Items"])
            if "LastEvaluatedKey" not in page or "Limit" in arguments:
                return items
            arguments["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def readings_since(self, device_id: str, since: str) -> list[dict]:
        items = self._query(
            KeyConditionExpression=Key("pk").eq("READING#" + device_id) & Key("sk").gte(since))
        return [_reading(item) for item in items]

    def latest_reading(self, device_id: str) -> dict | None:
        items = self._query(
            KeyConditionExpression=Key("pk").eq("READING#" + device_id), ScanIndexForward=False, Limit=1)
        return _reading(items[0]) if items else None

    def devices(self) -> list[dict]:
        """Every device, real sensors first, most recently heard from first."""
        devices = []
        for item in self._query(KeyConditionExpression=Key("pk").eq("DEVICE")):
            item = _decode(item)
            devices.append({
                "device_id": item["sk"],
                "device_name": item.get("device_name"),
                "simulated": bool(item.get("simulated")),
                "last_measured_at": item.get("last_measured_at"),
                "readings": item.get("readings", 0),
            })
        devices.sort(key=lambda device: device["last_measured_at"] or "", reverse=True)
        devices.sort(key=lambda device: device["simulated"])
        return devices

    def get_state(self, device_id: str, name: str) -> dict | None:
        item = self.table.get_item(Key={"pk": "STATE#" + device_id, "sk": name}).get("Item")
        if not item:
            return None
        return {"state": item["state"], "reading_at": item["reading_at"], "last_notified": item.get("last_notified")}

    def set_state(self, device_id: str, name: str, state: str, reading_at: str, last_notified: str | None) -> None:
        self.table.put_item(Item=_encode({
            "pk": "STATE#" + device_id, "sk": name,
            "state": state, "reading_at": reading_at, "last_notified": last_notified,
        }))


def _reading(item: dict) -> dict:
    values = _decode(item)
    reading = {field: values.get(field) for field in READING_FIELDS}
    reading["simulated"] = bool(reading["simulated"])
    return reading
