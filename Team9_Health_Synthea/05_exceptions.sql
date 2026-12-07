CREATE TABLE ImportException (
    SourceFile VARCHAR(64) NOT NULL,
    SourceRow INT UNSIGNED NOT NULL,
    Reason VARCHAR(160) NOT NULL,
    RawRecord JSON NOT NULL,
    PRIMARY KEY (SourceFile, SourceRow)
) ENGINE=InnoDB;
