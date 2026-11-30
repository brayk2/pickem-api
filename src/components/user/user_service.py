from peewee import DoesNotExist, IntegrityError, fn
from src.security.security_models import DecodedToken
from src.security.security_exceptions import InvalidTokenException
from src.components.email.email_models import EmailMessage
from src.components.roles.roles_service import RolesService
from src.components.user.password_generator import gen_pass
from src.components.user.user_exceptions import (
    UserNotFoundException,
    PermissionDeniedException,
    BadRequestException,
)
from src.components.user.user_models import (
    UserDto,
    UpdateUserPasswordRequest,
    UpdateUserRequest,
)
from src.config.base_service import BaseService
from src.integrations.queue_service import QueueService
from src.models.db_models import UserModel
from src.security.oauth_service import OAuthService
from src.util.injection import dependency, inject


@dependency
class UserService(BaseService):
    """
    Service class for managing user-related operations.
    """

    @inject
    def __init__(
        self,
        roles_service: RolesService,
        oauth_service: OAuthService,
        queue_service: QueueService,
    ):
        """
        UserService constructor.

        :param roles_service: Injected instance of RolesService for managing user roles.
        """
        self.roles_service = roles_service
        self.oauth_service = oauth_service
        self.queue_service = queue_service

    def get_user_by_username(self, username: str) -> UserModel | None:
        """
        Fetches a user by their username.

        :param username: The username to search for.
        :return: UserModel instance if found, None otherwise.
        """
        self.logger.info(f"Fetching user by username: {username}")
        try:
            # Case-insensitive: usernames are lowercase now, but accounts made
            # before that may still hold capitals and must keep resolving.
            user = UserModel.get(
                fn.LOWER(UserModel.username) == (username or "").strip().lower()
            )
            self.logger.info(f"User '{username}' found.")
            return user
        except DoesNotExist:
            self.logger.error(f"Failed to find user: {username}")
            return None
        except Exception as e:
            raise e

    def get_user_by_email(self, email: str) -> UserModel | None:
        """
        Fetches a user by their email address.

        :param email: The email address to search for.
        :return: UserModel instance if found, None otherwise.
        """
        self.logger.info(f"Fetching user by email: {email}")
        try:
            user = UserModel.get(email=email)
            self.logger.info(f"User '{email}' found.")
            return user
        except DoesNotExist:
            self.logger.error(f"Failed to find user: {email}")
            return None
        except Exception as e:
            raise e

    def validate_user_from_decoded_token(
        self, decoded_token: DecodedToken
    ) -> DecodedToken:
        """
        Validates the user from the decoded token and updates the roles.

        :param decoded_token: The decoded JWT containing user information.
        :return: The updated DecodedToken with roles.
        :raises InvalidTokenException: If the user does not exist.
        """
        self.logger.info(f"Validating user in system for token: {decoded_token}")

        # Check if the user exists in the system
        if user := self.get_user_by_username(decoded_token.sub):
            # Update roles in the token with the latest roles from the database
            decoded_token.roles = self.roles_service.get_roles_for_user(user)
            return decoded_token

        self.logger.error(f"User not found for token: {decoded_token}")
        raise InvalidTokenException()

    def validate_token(self, encoded_token: str) -> DecodedToken:
        decoded_token = self.oauth_service.decode_token(encoded_token)
        return self.validate_user_from_decoded_token(decoded_token)

    def create_user(
        self,
        first_name: str,
        last_name: str,
        username: str,
        email: str,
        password_hash: str,
        groups: list[str] | None = None,
    ) -> UserModel:
        """
        Creates a new user and assigns the default role.

        :param first_name: The first name for the new user.
        :param last_name: The last name for the new user.
        :param username: The username for the new user.
        :param email: The email for the new user.
        :param password_hash: The hashed password for the new user.
        :return: The created UserModel instance.
        """
        self.logger.info(f"Creating user: {username}")
        user = UserModel.create(
            username=username, email=email, password_hash=password_hash
        )

        user.first_name = first_name
        user.last_name = last_name
        user.save()

        # No global role is assigned on creation: being a player is a property of
        # league membership (league_member), not a system-wide role. Only `admin`
        # lives in the global group table.
        for group in groups or []:
            self.add_user_to_role(username=user.username, role_name=group)

        self.logger.info(f"User '{username}' created successfully.")
        return user

    def invite_user(
        self, first_name: str, last_name: str, username: str, email: str
    ) -> dict:
        """
        Creates a user with a generated password and emails them their login.

        :return: A message naming who was notified and where.
        """
        password = gen_pass()
        user = self.create_user(
            first_name=first_name,
            last_name=last_name,
            username=username,
            email=email,
            password_hash=self.oauth_service.get_password_hash(password=password),
        )
        return self.notify_password(user=user, password=password)

    def delete_user(self, username: str) -> None:
        """
        Deletes a user from the system.

        :param username: The username of the user to delete.
        :raises UserNotFoundException: If the user does not exist.
        """
        self.logger.info(f"Deleting user: {username}")
        if user := self.get_user_by_username(username):
            user.delete_instance(recursive=True)
            self.logger.info(f"User '{username}' deleted successfully.")
            return

        self.logger.error(f"User '{username}' not found.")
        raise UserNotFoundException(username=username)

    def update_password(
        self, username: str, update_password_request: UpdateUserPasswordRequest
    ) -> UserDto:
        """
        Deletes a user from the system.

        :param username: The username of the user to update password.
        :param update_password_request: The old and new passwords to update.
        :raises UserNotFoundException: If the user does not exist.
        """

        if update_password_request.new_password == update_password_request.old_password:
            raise BadRequestException("passwords cannot match")

        if user := self.get_user_by_username(username=username):
            self.logger.info(f"found user for {username}")
            if not self.oauth_service.verify_password(
                plain_password=update_password_request.old_password,
                hashed_password=user.password_hash,
            ):
                self.logger.error(f"failed to validate password for user {username}")
                raise PermissionDeniedException(
                    detail=f"Invalid password for user {username}"
                )

            self.logger.info(f"updating password for user {username}")
            user.password_hash = self.oauth_service.get_password_hash(
                password=update_password_request.new_password
            )
            user.save()

            return UserDto.model_validate(user)

        self.logger.info(f"unable to fund user {username}")
        raise UserNotFoundException(username=username)

    def _validate_current_user(self, username: str, token: DecodedToken):
        if token.sub.lower() != username.strip().lower():
            self.logger.warning(
                f"user {token.sub} is attempting to update a user profile that is not theirs"
            )
            if token.is_admin:
                self.logger.info("user is admin, allowing profile update")
                return
            raise PermissionDeniedException(
                detail=f"{token.sub} does not have permission to update {username}"
            )

    def update_user_profile(
        self, username: str, update_user_request: UpdateUserRequest, token: DecodedToken
    ) -> UserDto:
        """
        Get a user from by username.

        :param username: The username of the user to update.
        :param update_user_request: The updated user fields.
        :param token: Token used to validate permissions.
        :raises UserNotFoundException: If the user does not exist.
        """

        # validate that user is logged in or admin / commissioner
        self._validate_current_user(username=username, token=token)

        self.logger.info(f"Updating user: {username}")
        if user := self.get_user_by_username(username):
            self.logger.info(f"Found user '{username}'")

            user.username = update_user_request.username or user.username
            user.first_name = update_user_request.first_name or user.first_name
            user.last_name = update_user_request.last_name or user.last_name
            user.save()

            return UserDto.model_validate(user)

        self.logger.error(f"User '{username}' not found.")
        raise UserNotFoundException(username=username)

    def get_user(self, username: str) -> UserDto:
        """
        Get a user from by username.

        :param username: The username of the user to fetch.
        :raises UserNotFoundException: If the user does not exist.
        """
        self.logger.info(f"Fetching user: {username}")
        if user := self.get_user_by_username(username):
            self.logger.info(f"Found user '{username}'")
            roles = self.roles_service.get_roles_for_user(user=user)

            user_dto = UserDto.model_validate(user)
            user_dto.groups = roles
            return user_dto

        self.logger.error(f"User '{username}' not found.")
        raise UserNotFoundException(username=username)

    def add_user_to_role(self, username: str, role_name: str) -> None:
        """
        Adds a user to a specific role.

        :param username: The username of the user to add to the role.
        :param role_name: The name of the role to assign to the user.
        """
        self.logger.info(f"Adding user '{username}' to role '{role_name}'")
        user = self.get_user_by_username(username)
        if not user:
            self.logger.error(f"User '{username}' not found.")
            raise UserNotFoundException(username=username)

        self.roles_service.manage_user_roles(username=username, role_name=role_name)
        self.logger.info(f"User '{username}' added to role '{role_name}' successfully.")

    def list_users(self) -> list[UserDto]:
        self.logger.info("listing users in db")
        return [
            UserDto.from_orm(user)
            for user in UserModel.select().order_by(UserModel.username)
        ]

    def notify_password(self, user: UserModel, password: str) -> dict:
        # notify user with new password
        subject = "Pickem Login Credentials"

        intro = (
            "Here are your PickEm credentials, please login and change your password.\n"
        )
        username_line = f"Username: {user.username}"
        password_line = f"Password: {password}"
        site_line = "\nWebsite: https://pickem-webapp.vercel.app/login"

        body = "\n".join([intro, username_line, password_line, site_line])

        message_parts = [
            {"content": body, "subtype": "plain"},
        ]

        self.queue_service.send_email(
            EmailMessage(
                recipient=user.email,
                subject=subject,
                message_parts=message_parts,
                sender_email="pickem@gmail.com",  # optional override, otherwise defaults to creds.login
            )
        )

        return {
            "message": f"Login details for user {user.username} queued for delivery to {user.email}."
        }

    def reset_password(self, username: str) -> dict:
        user = self.get_user_by_username(username=username)

        password = gen_pass()
        user.password_hash = self.oauth_service.get_password_hash(password=password)
        user.save()

        return self.notify_password(user=user, password=password)
