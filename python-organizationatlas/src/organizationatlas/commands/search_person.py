"""Search persons command."""

from organizationatlas.helpers import search_person

from ._base import make_command

search_person_command = make_command(
    search_person,
    api_command="search_person",
    arg_name="query",
    description="Search persons (use --query name)",
)
