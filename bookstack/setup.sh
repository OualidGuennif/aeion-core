#!/bin/bash
# The BookStack container runs this at each start, once its database is ready.
exec s6-setuidgid abc php /config/www/themes/aeion/setup.php
