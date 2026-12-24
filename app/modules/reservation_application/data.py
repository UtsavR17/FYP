"""
Reads of motorbike reservation applications (Task 69), shared by the review pages, the sale form and
the motorbike edit form.

Always through the staff function list_reservation_applications(), never the table: an application
whose deadline has passed can still be stored as Pending or Approved, and only the function gives
the real status. The rows hold the storage paths of the documents: never log or render them.
"""

LIST_RPC = 'list_reservation_applications'

STATUS_PENDING = 'Pending'
STATUS_APPROVED = 'Approved'
STATUS_PAID = 'Paid'
STATUS_REJECTED = 'Rejected'
STATUS_EXPIRED = 'Expired'
STATUSES = [STATUS_PENDING, STATUS_APPROVED, STATUS_PAID, STATUS_REJECTED, STATUS_EXPIRED]

# The motorbike is held for the applicant while the application is in one of these.
HOLDING_STATUSES = (STATUS_PENDING, STATUS_APPROVED)
BIKE_HELD_MSG = ('This motorbike is held for reservation application {application}. '
                 'It cannot be sold unless that application is rejected or expires.')


def fetch_applications(client):
    """
    Every application, newest first. Raises on a database error (NOT_STAFF included). The API
    returns at most 1000 rows; an application holds a bike for 5 days at most, so an older one
    can never be missing from held_bikes().
    """
    return client.rpc(LIST_RPC).execute().data or []


def held_bikes(client):
    """{NB_ID: application id} of every motorbike held by an application. Raises like above."""
    return {
        row.get('bike_id'): row.get('application_id')
        for row in fetch_applications(client) if row.get('status') in HOLDING_STATUSES
    }
