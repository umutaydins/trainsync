"""Every model module, so `Base.metadata` knows all tables (Alembic, `create_all`, FK targets).

Import `Base` from here, not from `trainsync.core.orm`, wherever the whole schema matters.
"""

from trainsync.core.orm import Base
from trainsync.modules.activities import models as activities
from trainsync.modules.apple_health import models as apple_health
from trainsync.modules.auth import models as auth
from trainsync.modules.body import models as body
from trainsync.modules.chat import models as chat
from trainsync.modules.checkin import models as checkin
from trainsync.modules.hevy import models as hevy
from trainsync.modules.notifications import models as notifications
from trainsync.modules.nutrition import models as nutrition
from trainsync.modules.proposals import models as proposals
from trainsync.modules.stats import models as stats
from trainsync.modules.strava import models as strava
from trainsync.modules.sync import models as sync
from trainsync.modules.training import models as training
from trainsync.modules.users import models as users

MODEL_MODULES = (
    activities,
    apple_health,
    auth,
    body,
    chat,
    checkin,
    hevy,
    notifications,
    nutrition,
    proposals,
    stats,
    strava,
    sync,
    training,
    users,
)

__all__ = ["MODEL_MODULES", "Base"]
