from fastapi import APIRouter

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

# (Remove everything from the start of the file to the end of the last Printful webhook handler function) 