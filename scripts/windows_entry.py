"""PyInstaller entry point; the package launcher remains importable in tests."""
from ai_company.windows_launcher import main


if __name__ == "__main__":
    main()
