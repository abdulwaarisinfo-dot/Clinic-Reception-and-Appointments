from pydantic import Field

from .common import MongoModel


class Branch(MongoModel):
    name: str = Field(min_length=2, max_length=80)
    address: str = Field(min_length=3, max_length=200)
    city: str = "Karachi"
    phone: str = Field(min_length=5, max_length=30)
    active: bool = True


