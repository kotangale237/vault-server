"""How a database row is kept as JSON on a review item, without losing anything.

A difference stores the rows it was found between (what the Vault holds, what the upload holds) as
JSON. Approving it later writes that JSON copy into the baseline, so the copy must be exact. Django's
default encoder is not: it cuts timestamps from microseconds to milliseconds, which made an approved
row look changed again at the next upload, forever (Fusion's Django timestamps carry microseconds).
This encoder keeps every digit, and writes moments in UTC so the same instant always has one spelling.
"""
import datetime

from django.core.serializers.json import DjangoJSONEncoder


class ExactJSONEncoder(DjangoJSONEncoder):
    def default(self, o):
        if isinstance(o, datetime.datetime):
            if o.tzinfo is not None:
                o = o.astimezone(datetime.timezone.utc)
            return o.isoformat()
        if isinstance(o, datetime.time):
            return o.isoformat()
        if isinstance(o, (bytes, memoryview)):
            return bytes(o).hex()
        return super().default(o)
