"""テストとローカル起動で使うテーブル。定義は terraform/dynamodb.tf と揃える。"""


def create_tables(resource, devices="devices", events="events"):
    resource.create_table(
        TableName=devices,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": "device_id", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "device_id", "KeyType": "HASH"}],
    )
    resource.create_table(
        TableName=events,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("device_id", "event_id", "feed")],
        KeySchema=[{"AttributeName": "device_id", "KeyType": "HASH"}, {"AttributeName": "event_id", "KeyType": "RANGE"}],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "feed",
                "KeySchema": [{"AttributeName": "feed", "KeyType": "HASH"}, {"AttributeName": "event_id", "KeyType": "RANGE"}],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    )
