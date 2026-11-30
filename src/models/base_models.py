from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict
from pydantic.alias_generators import to_camel


class BaseDto(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True, from_attributes=True, alias_generator=to_camel
    )


def normalize_username(value):
    """Usernames are lowercase everywhere; trim and lowercase whatever is sent."""
    if isinstance(value, str):
        return value.strip().lower()
    return value


# Use for every request field that carries a username a person typed, so
# "John.Doe" and "john.doe" can never become two accounts or fail a login.
Username = Annotated[str, BeforeValidator(normalize_username)]
