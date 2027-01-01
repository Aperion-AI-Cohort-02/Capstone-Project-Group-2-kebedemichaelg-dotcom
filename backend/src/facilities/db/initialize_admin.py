"""Offline first-admin setup; invoke locally, never via a web endpoint."""
import argparse
from getpass import getpass, GetPassWarning
from pathlib import Path
import warnings
from .user_access import UserAccess, valid_new_password

def main():
    parser=argparse.ArgumentParser(description="Initialize the first standalone administrator.")
    parser.add_argument("--database",required=True,type=Path)
    parser.add_argument("--username",required=True)
    parser.add_argument("--role",choices=("admin","hr"),default="admin",help="Bootstrap the first admin, then one HR reviewer.")
    args=parser.parse_args()
    path=args.database.resolve()
    if path.name != "user-access.sqlite" or not path.parent.is_dir():
        parser.error("Specify the intended user-access.sqlite in an existing isolated data directory.")
    # Abort rather than fall back to echoed input on a noninteractive terminal.
    with warnings.catch_warnings():
        warnings.simplefilter("error",GetPassWarning)
        password=getpass(f"New {args.role} password (15+ characters): ")
        confirmation=getpass("Confirm password: ")
    if password != confirmation or not valid_new_password(password):
        parser.error("Passwords must match and contain 15 to 512 characters.")
    store=UserAccess(path)
    provision=store.create_initial_admin if args.role=="admin" else store.create_initial_hr
    if not provision(args.username,password):
        parser.error("Initialization refused: account already exists, prerequisites not met, or invalid name.")
    print(f"Initial {args.role} created. No password saved in environment or printed.")

if __name__=="__main__":
    main()
