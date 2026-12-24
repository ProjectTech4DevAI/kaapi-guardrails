from sqlmodel import Session, create_engine, select

from app.core.config import settings

# hide_parameters: SQLAlchemy error messages otherwise embed the bound
# parameters, which include end-user text (response_text, validator values),
# and those messages reach logs and Sentry via logger.exception.
engine = create_engine(str(settings.SQLALCHEMY_DATABASE_URI), hide_parameters=True)


# All SQLModel models must be imported (app.models) before this, or relationship
# initialization can fail: https://github.com/fastapi/full-stack-fastapi-template/issues/28


def init_db(session: Session) -> None:
    # Tables are created via Alembic migrations, not here.
    pass
